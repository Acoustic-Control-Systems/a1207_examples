"""Extract the signed waveform and raw header metadata from an A1207 BIN.

Usage: python extract_a1207.py measurement.bin
Only Python's standard library is needed. See readme.md for the file format.
"""

import argparse
import csv
import json
import struct
import sys
from pathlib import Path


HEADER_SIZE = 100

# The 100-byte header stores fields consecutively without alignment padding.
# Offsets below count from byte zero.
# Each entry is (JSON field name, byte offset, struct format).
# '<' is added when unpacking: little-endian, with standard sizes, no padding.
# 'h' is a signed 16-bit integer, 'B' is an unsigned byte, '10h' is ten shorts.
# All numeric header values are kept in their stored form, including reserved
# fields. Names ending in _x100 or _x10000 indicate a stored scale factor;
# divide by that factor when interpreting the value, not when reading bytes.
HEADER_FIELDS = (
    ("packet_size_bytes", 6, "h"),
    ("protocol_version", 8, "h"),
    ("design_version_x100", 10, "h"),
    ("system_reserved_1", 12, "h"),
    ("system_reserved_2", 14, "h"),
    ("speed_m_s", 16, "h"),
    ("metric", 18, "h"),  # 0 = imperial units, 1 = metric units.
    ("editable_memory_reserved_1", 20, "h"),
    ("editable_memory_reserved_2", 22, "h"),
    ("mode", 24, "h"),
    ("gain_db", 26, "h"),  # -1 means automatic gain adjustment.
    ("start_vector_samples", 28, "h"),
    ("end_vector_samples", 30, "h"),
    ("first_gate_start_samples", 32, "h"),
    ("first_gate_end_samples", 34, "h"),
    ("first_gate_level_percent", 36, "B"),
    ("second_gate_level_percent", 37, "B"),
    ("vector_compression_factor", 38, "h"),
    ("second_gate_start_samples", 40, "h"),
    ("second_gate_end_samples", 42, "h"),
    ("auto_gate_start_samples", 44, "h"),
    ("auto_gate_end_samples", 46, "h"),
    ("method", 48, "h"),
    # Each result is split into integer and fractional components. Combine
    # each pair as high + low / 10000. These are not 32-bit integers.
    ("result_high_samples", 50, "h"),
    ("result_low_samples_x10000", 52, "h"),
    ("result_high_us", 54, "h"),
    ("result_low_us_x10000", 56, "h"),
    ("result_display_high", 58, "h"),
    ("result_display_low_x10000", 60, "h"),
    ("noise", 62, "10h"),  # Ten values occupy bytes 62 through 81.
    ("pep_delay_samples_x100", 82, "h"),
    ("pep_delay_pseudo_samples_x100", 84, "h"),
    ("sampling_mhz", 86, "h"),
    ("event_variable", 88, "h"),
    ("battery_status", 90, "h"),
    ("uncompressed_vector_length_samples", 92, "h"),
    ("compressed_vector_length_bytes", 94, "h"),
    ("pep_type", 96, "h"),  # Probe type.
    ("contact_status", 98, "B"),
    ("contact_status_255", 99, "B"),
)


def _unpack_vector(payload):
    """Decode complete 10-byte groups into signed 10-bit amplitude counts."""
    samples = []
    for words in struct.iter_unpack("<5H", payload):
        # Five unsigned 16-bit words contain 80 bits, i.e. eight 10-bit
        # samples. Each word is stored little-endian, but the samples run
        # from the most significant bits of the FIRST word to the least
        # significant bits of the LAST word. Reading the whole payload as
        # little-endian 10-bit fields would therefore give the wrong order.
        packed = 0
        for word in words:
            packed = (packed << 16) | word

        for shift in range(70, -1, -10):
            value = (packed >> shift) & 0x3FF
            # The top bit of a 10-bit sample is its sign bit. Convert the
            # two's-complement representation to a Python integer: unsigned
            # values 512..1023 represent signed values -512..-1.
            samples.append(value - 1024 if value >= 512 else value)
    return samples


def read_bin(path):
    """Return (metadata, samples); raise OSError or ValueError for bad input."""
    data = Path(path).read_bytes()
    if len(data) < HEADER_SIZE:
        raise ValueError("File is shorter than the 100-byte A1207 header")
    if data[:6] != b"Start\0":
        raise ValueError("Expected the six-byte A1207 marker 'Start' plus NUL")

    # Keep the NUL terminator in the JSON string as \u0000 so that even the
    # marker's original content is preserved. JSON also supports the noise
    # table as a list; every other numeric field contains one scalar value.
    metadata = {"start_flag": data[:6].decode("ascii")}
    for name, offset, format_code in HEADER_FIELDS:
        values = struct.unpack_from("<" + format_code, data, offset)
        metadata[name] = values[0] if len(values) == 1 else list(values)

    payload_length = metadata["compressed_vector_length_bytes"]
    if payload_length < 0 or payload_length % 10:
        raise ValueError("Compressed vector length must be a nonnegative multiple of 10")
    payload_end = HEADER_SIZE + payload_length
    if len(data) < payload_end:
        raise ValueError("File ends before the vector length declared in the header")

    # Trust the vector's own byte-length field, not the remaining file size
    # or the separate uncompressed sample count. This avoids decoding any
    # trailing bytes as waveform data. Zero-length vectors are valid here.
    samples = _unpack_vector(data[HEADER_SIZE:payload_end])
    metadata["sample_count"] = len(samples)
    metadata["file_size_bytes"] = len(data)
    metadata["trailing_byte_count"] = len(data) - payload_end
    return metadata, samples


def main(argv=None):
    """Read one BIN file and write its vector CSV and metadata JSON beside it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="A1207 measurement .bin file")
    input_path = parser.parse_args(argv).input

    try:
        # Decode and validate everything before creating output files.
        metadata, samples = read_bin(input_path)
        vector_path = input_path.with_suffix(".vector.csv")
        metadata_path = input_path.with_suffix(".metadata.json")
        # The input is only read. Existing generated CSV/JSON files are
        # replaced on each run. newline='' lets csv handle line endings.
        with vector_path.open("w", newline="", encoding="utf-8") as output:
            writer = csv.writer(output)
            writer.writerow(("index", "amplitude"))
            writer.writerows(enumerate(samples))
        with metadata_path.open("w", encoding="utf-8") as output:
            json.dump(metadata, output, indent=2)
            output.write("\n")
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    print(f"Wrote {len(samples)} samples to {vector_path}")
    print(f"Wrote metadata to {metadata_path}")
    return 0


if __name__ == "__main__":
    # Importing read_bin() from another script does not run the CLI.
    raise SystemExit(main())
