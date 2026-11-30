"""Synthetic PE fixtures only: no Windows APIs or executable loading."""

from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from windows_pe import PEFormatError, dependent_load_flags, require_app_local_loader_flags


def fixture(pe64: bool = True, flags: int = 0xA00) -> bytearray:
    image = bytearray(0x400)
    image[:2] = b"MZ"
    struct.pack_into("<I", image, 0x3C, 0x80)
    image[0x80:0x84] = b"PE\0\0"
    optional_size = 0xF0 if pe64 else 0xE0
    struct.pack_into("<HH", image, 0x84, 0x8664 if pe64 else 0x14C, 1)
    struct.pack_into("<H", image, 0x94, optional_size)
    optional = 0x98
    struct.pack_into("<H", image, optional, 0x20B if pe64 else 0x10B)
    struct.pack_into("<I", image, optional + 60, 0x200)
    directories = optional + (112 if pe64 else 96)
    struct.pack_into("<I", image, directories - 4, 16)
    # winnt.h: WORD DependentLoadFlags follows CSDVersion at offset 0x4E/0x36.
    flags_offset = 0x4E if pe64 else 0x36
    config_size = flags_offset + 2
    struct.pack_into("<II", image, directories + 10 * 8, 0x1020, config_size)
    section = optional + optional_size
    image[section:section + 8] = b".rdata\0\0"
    struct.pack_into("<IIII", image, section + 8, 0x200, 0x1000, 0x200, 0x200)
    struct.pack_into("<I", image, 0x220, config_size)
    struct.pack_into("<H", image, 0x220 + flags_offset, flags)
    return image


class LoaderFlagsTest(unittest.TestCase):
    def test_flags_for_both_optional_header_formats(self):
        for pe64 in (False, True):
            with self.subTest(pe64=pe64):
                image = fixture(pe64)
                self.assertEqual(dependent_load_flags(image), 0xA00)
                require_app_local_loader_flags(image)

    def test_reject_system32_only_and_other_flags(self):
        for pe64 in (False, True):
            for flags in (0x800, 0, 0x1000):
                with self.subTest(pe64=pe64, flags=flags):
                    image = fixture(pe64, flags)
                    self.assertEqual(dependent_load_flags(image), flags)
                    with self.assertRaisesRegex(PEFormatError, "expected 0x0A00"):
                        require_app_local_loader_flags(image)

    def test_header_backed_directory(self):
        for pe64 in (False, True):
            with self.subTest(pe64=pe64):
                image = fixture(pe64)
                directories = 0x98 + (112 if pe64 else 96)
                size = 80 if pe64 else 56
                image[0x1B0:0x1B0 + size] = image[0x220:0x220 + size]
                struct.pack_into("<I", image, directories + 10 * 8, 0x1B0)
                self.assertEqual(dependent_load_flags(image), 0xA00)

    def test_truncated_image(self):
        for pe64 in (False, True):
            image = fixture(pe64)
            for size in (0, 1, 63, 0x83, 0x99, 0x1B0, 0x220, len(image) - 1):
                with self.subTest(pe64=pe64, size=size):
                    with self.assertRaises(PEFormatError):
                        dependent_load_flags(image[:size])

    def test_corrupt_headers_and_directory(self):
        for pe64 in (False, True):
            directories = 0x98 + (112 if pe64 else 96)
            section = 0x98 + (0xF0 if pe64 else 0xE0)
            cases = [
                (0, "<H", 0),                        # DOS signature
                (0x3C, "<I", 0xFFFFFFF0),          # e_lfanew out of bounds
                (0x80, "<I", 0),                   # PE signature
                (0x98, "<H", 0x107),               # ROM header unsupported
                (0x94, "<H", 2),                   # optional header too small
                (directories - 4, "<I", 10),        # missing data-directory entry
                (directories + 80, "<I", 0),        # absent load config
                (directories + 84, "<I", 4),        # directory too small
                (directories + 84, "<I", 0x1000),   # directory exceeds raw section
                (directories + 80, "<I", 0x5000),   # unmapped RVA
                (directories + 80, "<I", 0xFFFFFFF0),  # RVA range overflow
                (directories + 80, "<I", 0x1F0),    # spans headers and section
                (0x220, "<I", 4),                  # old structure lacks flag
                (0x220, "<I", 0x1000),             # size exceeds directory
                (section + 20, "<I", 0xFFFFFFF0),   # raw pointer outside file
                (section + 16, "<I", 0x20),         # virtual-only load config
            ]
            for offset, fmt, value in cases:
                with self.subTest(pe64=pe64, offset=offset, value=value):
                    image = fixture(pe64)
                    struct.pack_into(fmt, image, offset, value)
                    with self.assertRaises(PEFormatError):
                        dependent_load_flags(image)

    def test_overlapping_section_rvas(self):
        for pe64 in (False, True):
            with self.subTest(pe64=pe64):
                image = fixture(pe64)
                section = 0x98 + (0xF0 if pe64 else 0xE0)
                image[section + 40:section + 80] = image[section:section + 40]
                struct.pack_into("<H", image, 0x86, 2)
                with self.assertRaisesRegex(PEFormatError, "ambiguous"):
                    dependent_load_flags(image)


if __name__ == "__main__":
    unittest.main()
