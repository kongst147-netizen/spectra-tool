"""Generate two synthetic Gaussian spectra without any external input."""

import argparse
import csv
from math import exp
from pathlib import Path


def write_demo(directory: Path) -> tuple[Path, Path]:
    """Write two different wavelength grids with known peak positions."""
    directory.mkdir(parents=True, exist_ok=True)
    first = directory / "sample_a.txt"
    second = directory / "sample_b.csv"
    cases = (
        (first, "\t", range(400, 851), 480, 9, 0.9),
        (second, ",", range(420, 841, 2), 498, 13, 0.55),
    )
    for path, delimiter, wavelengths, center, sigma, amplitude in cases:
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, delimiter=delimiter, lineterminator="\n")
            writer.writerow(("Wavelength (nm)", "Intensity"))
            for wavelength in wavelengths:
                signal = 0.06 + amplitude * exp(-0.5 * ((wavelength - center) / sigma) ** 2)
                writer.writerow((wavelength, f"{signal:.12g}"))
    return first, second


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=Path("demo"))
    for path in write_demo(parser.parse_args().directory):
        print(path)
