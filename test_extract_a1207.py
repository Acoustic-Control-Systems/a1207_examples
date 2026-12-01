"""Synthetic format and command-line tests; no external packages or device needed."""

import csv
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import extract_a1207


def pack_samples(samples):
    """Independent test oracle: split a bit string into little-endian words."""
    if len(samples) % 8:
        raise ValueError("Fixtures need whole groups of eight samples")
    payload = bytearray()
    for start in range(0, len(samples), 8):
        bits = "".join(f"{value & 1023:010b}" for value in samples[start:start + 8])
        for offset in range(0, 80, 16):
            payload.extend(int(bits[offset:offset + 16], 2).to_bytes(2, "little"))
    return bytes(payload)


def make_packet(payload=b"", trailer=b""):
    # Use byte offsets directly so the fixture is independent of the field table.
    header = bytearray(100)
    header[:6] = b"Start\0"
    struct.pack_into("<h", header, 6, 100 + len(payload))
    struct.pack_into("<h", header, 94, len(payload))
    return header + payload + trailer


class ExtractA1207Tests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "measurement with spaces.bin"

    def read_packet(self, data):
        self.path.write_bytes(data)
        return extract_a1207.read_bin(self.path)

    def test_fixed_hex_fixture(self):
        # Five known little-endian words: 7fe0 0ffc 0000 7ff4 0200.
        # This fixed fixture is independent of pack_samples(). It exercises
        # the sign transition and samples crossing word boundaries. For
        # example, word 0 ends in 0x20: its low six bits plus word 1's high
        # four bits make 0x200 (-512). Word 1's middle ten bits are 0x3ff (-1).
        payload = bytes.fromhex("e0 7f fc 0f 00 00 f4 7f 00 02")
        _, samples = self.read_packet(make_packet(payload))
        self.assertEqual(samples, [511, -512, -1, 0, 1, -1, 256, -512])

    def test_every_value_at_every_position(self):
        expected = []
        for value in range(-512, 512):
            # Each position takes all 1024 signed values over these groups.
            expected.extend([value] * 8)
        _, samples = self.read_packet(make_packet(pack_samples(expected)))
        self.assertEqual(samples, expected)

    def test_3400_payload_bytes_are_2720_samples(self):
        expected = [(-512 + index % 1024) for index in range(2720)]
        payload = pack_samples(expected)
        self.assertEqual(len(payload), 3400)
        metadata, samples = self.read_packet(make_packet(payload))
        self.assertEqual(metadata["sample_count"], 2720)
        self.assertEqual(metadata["file_size_bytes"], 3500)
        self.assertEqual(samples, expected)

    def test_metadata_offsets_signedness_and_noise(self):
        packet = make_packet()
        for offset, value in ((8, 3), (10, 347), (12, -123), (14, 456),
                              (16, 5900), (18, 1), (20, 77), (22, -88),
                              (26, -1), (28, 120), (38, 2), (50, 42),
                              (52, 1250), (82, 12345), (84, -456), (86, 50),
                              (88, 1234), (90, 99), (92, 2720), (96, 1)):
            struct.pack_into("<h", packet, offset, value)
        struct.pack_into("<10h", packet, 62, -10, -9, -8, -7, -6, 1, 2, 3, 4, 5)
        packet[36], packet[37], packet[98], packet[99] = 17, 239, 3, 251
        metadata, samples = self.read_packet(packet)
        expected = {
            "start_flag": "Start\0", "protocol_version": 3,
            "design_version_x100": 347, "system_reserved_1": -123,
            "system_reserved_2": 456, "speed_m_s": 5900, "metric": 1,
            "editable_memory_reserved_1": 77, "editable_memory_reserved_2": -88,
            "gain_db": -1, "start_vector_samples": 120,
            "vector_compression_factor": 2, "result_high_samples": 42,
            "result_low_samples_x10000": 1250,
            "noise": [-10, -9, -8, -7, -6, 1, 2, 3, 4, 5],
            "pep_delay_samples_x100": 12345,
            "pep_delay_pseudo_samples_x100": -456, "sampling_mhz": 50,
            "event_variable": 1234, "battery_status": 99,
            "uncompressed_vector_length_samples": 2720, "pep_type": 1,
            "first_gate_level_percent": 17, "second_gate_level_percent": 239,
            "contact_status": 3, "contact_status_255": 251,
        }
        for name, value in expected.items():
            with self.subTest(field=name):
                self.assertEqual(metadata[name], value)
        self.assertEqual(samples, [])
        # 41 header entries (including flag and noise list), plus 3 file facts.
        self.assertEqual(len(metadata), 44)

    def test_zero_payload_and_extra_bytes(self):
        for payload in (b"", b"\0" * 10):
            with self.subTest(payload_length=len(payload)):
                metadata, samples = self.read_packet(make_packet(payload, b"trailer"))
                self.assertEqual(samples, [0] * (len(payload) * 8 // 10))
                self.assertEqual(metadata["trailing_byte_count"], 7)

    def test_rejects_malformed_files(self):
        bad_magic = make_packet()
        bad_magic[0] = ord("X")
        negative = make_packet()
        struct.pack_into("<h", negative, 94, -10)
        odd_length = make_packet(b"\0" * 11)
        truncated = make_packet(b"\0" * 10)[:-1]
        for data in (b"", b"Start\0", make_packet()[:99], bad_magic,
                     negative, odd_length, truncated):
            with self.subTest(size=len(data), prefix=bytes(data[:6])):
                with self.assertRaises(ValueError):
                    self.read_packet(data)

    def run_cli(self, path):
        return subprocess.run(
            [sys.executable, "-B", str(Path(extract_a1207.__file__)), str(path)],
            capture_output=True, text=True, check=False,
        )

    def test_cli_writes_csv_json_and_preserves_input(self):
        expected = [-512, -1, 0, 1, 511, -2, 255, -256]
        original = make_packet(pack_samples(expected))
        self.path.write_bytes(original)
        result = self.run_cli(self.path)
        self.assertEqual(result.returncode, 0, result.stderr)
        with self.path.with_suffix(".vector.csv").open(newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0], ["index", "amplitude"])
        self.assertEqual(rows[1:], [[str(i), str(v)] for i, v in enumerate(expected)])
        metadata = json.loads(self.path.with_suffix(".metadata.json").read_text())
        self.assertEqual(metadata["sample_count"], 8)
        self.assertEqual(metadata["packet_size_bytes"], 110)
        self.assertEqual(metadata["noise"], [0] * 10)
        self.assertEqual(self.path.read_bytes(), original)

    def test_cli_errors_do_not_create_output_files(self):
        for contents in (None, b"not an A1207 file"):
            if contents is not None:
                self.path.write_bytes(contents)
            result = self.run_cli(self.path)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Error:", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertFalse(self.path.with_suffix(".vector.csv").exists())
            self.assertFalse(self.path.with_suffix(".metadata.json").exists())

    def test_cli_rejects_directory_without_traceback(self):
        result = self.run_cli(".")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Error:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
