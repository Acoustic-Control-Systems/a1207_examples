# A1207 BIN extraction example

[extract_a1207.py](extract_a1207.py) reads an A1207 Pen Gauge measurement BIN
file and extracts its waveform vector and header metadata. It uses only the
Python standard library. No packages need to be installed.

## Run

Use Python 3.9 or newer. From this directory:

```console
python extract_a1207.py "path/to/measurement.bin"
```

On Windows, `py -3` can be used instead of `python`.

The script writes two UTF-8 files next to the input:

| Output | Contents |
| --- | --- |
| `measurement.vector.csv` | One row per sample, with `index` and signed `amplitude` columns. |
| `measurement.metadata.json` | All fields from the 100-byte header, plus the decoded sample count and file size. |

Existing output files with these names are overwritten when the script is run
again. The input BIN file is only read.

The CSV uses a comma as its delimiter. Plot `amplitude` against `index` to see the
waveform. Values are signed instrument counts in the range **-512 to 511**;
they are not calibrated voltages or acoustic amplitudes.

You can also import the reader without writing output files:

```python
from extract_a1207 import read_bin

metadata, samples = read_bin("path/to/measurement.bin")
```

## How the file is decoded

A measurement BIN file has the following layout:

```text
0                         100                          100 + payload length
| 100-byte header         | packed waveform payload   | optional trailing bytes
```

Offsets count from zero. The first six bytes must be `Start` followed by a NUL
byte. Header values use little-endian byte order. The script's commented field
table gives every header field's name, offset and storage type, including the
reserved fields and ten-element noise table.

The signed 16-bit value at offset **94** gives the payload length in bytes.
Only that many bytes are decoded, starting at offset **100**. A zero-length
payload is supported. Extra bytes after the declared payload are counted as
`trailing_byte_count` in the metadata and are not interpreted as samples.

Each group of ten payload bytes contains five little-endian 16-bit words.
Concatenating those words in order gives eight consecutive 10-bit samples,
starting with the most significant bits. Values from 512 to 1023 are converted
to negative values by subtracting 1024. Thus **3400 payload bytes produce
2720 samples**. Reading the payload directly as 8-bit or 16-bit samples will
not reproduce the waveform.

## Interpreting metadata

Header values are retained in their stored form. In particular:

- `design_version_x100` is the design version multiplied by 100.
- `pep_delay_samples_x100` and `pep_delay_pseudo_samples_x100` are stored in
  hundredths of a sample; divide by 100.
- Each result has a high and low component. Combine them as
  `high + low / 10000`, for the sample result, microsecond result and displayed
  result respectively.
- Vector and gate positions are sample coordinates. The vector compression
  factor describes the spacing between successive vector points in sample
  coordinates; it is separate from the 10-bit storage packing.
- The sampling-rate field is in MHz, sound speed is in m/s, and gain is in dB.
  A gain value of -1 denotes automatic gain control.

The CSV uses a zero-based vector index. Converting indices to time or depth
requires the vector start, compression factor, probe-delay correction and,
for depth, sound speed. The script does not perform those conversions or
rectify the signed amplitudes.

The script extracts the waveform stored in the measurement file. It supports
the 100-byte header layout described above and does not auto-detect other
layouts or validate a checksum.

## Tests

Run the standard-library tests with:

```console
python -B -m unittest -v
```

The tests use synthetic packets, including signed sample boundaries, header
fields, malformed input and a command-line export. They do not replace a
comparison of a real measurement export with its corresponding A-scan image.
