"""Read Windows loader flags from a PE file without loading executable code."""

import struct


class PEFormatError(ValueError):
    pass


# Prefixes through CSDVersion, taken from Microsoft's winnt.h layouts:
# https://learn.microsoft.com/windows/win32/api/winnt/ns-winnt-image_load_config_directory32
# https://learn.microsoft.com/windows/win32/api/winnt/ns-winnt-image_load_config_directory64
# '<' fixes Windows DWORD/WORD/ULONGLONG widths independent of the host ABI.
_FLAGS_OFFSET = {
    0x10B: struct.calcsize("<IIHH10IH"),
    0x20B: struct.calcsize("<IIHHIII6QIH"),
}


def dependent_load_flags(image: bytes) -> int:
    """Return IMAGE_LOAD_CONFIG_DIRECTORY.DependentLoadFlags (PE32 or PE32+).

    Header and RVA layout follows Microsoft's PE/COFF specification:
    https://learn.microsoft.com/windows/win32/debug/pe-format
    Invalid, truncated, missing, or virtual-only data raises PEFormatError.
    """
    def require(offset: int, size: int) -> None:
        if offset < 0 or size < 0 or offset + size > len(image):
            raise PEFormatError("Truncated PE data")

    def read(fmt: str, offset: int) -> tuple:
        require(offset, struct.calcsize(fmt))
        return struct.unpack_from(fmt, image, offset)

    require(0, 64)
    if image[:2] != b"MZ":
        raise PEFormatError("Missing DOS signature")
    pe = read("<I", 0x3C)[0]
    require(pe, 24)
    if pe < 64 or image[pe:pe + 4] != b"PE\0\0":
        raise PEFormatError("Missing PE signature")
    section_count = read("<H", pe + 6)[0]
    optional_size = read("<H", pe + 20)[0]
    optional = pe + 24
    require(optional, optional_size)
    if optional_size < 2:
        raise PEFormatError("Missing optional header")
    magic = read("<H", optional)[0]
    if magic not in _FLAGS_OFFSET:
        raise PEFormatError("Unsupported optional-header magic")
    directories = 96 if magic == 0x10B else 112
    load_config_entry = directories + 10 * 8
    if optional_size < load_config_entry + 8:
        raise PEFormatError("Optional header has no load-config directory")
    if read("<I", optional + directories - 4)[0] <= 10:
        raise PEFormatError("Load-config directory is absent")
    headers_size = read("<I", optional + 60)[0]
    section_table = optional + optional_size
    require(section_table, section_count * 40)
    if headers_size < section_table + section_count * 40:
        raise PEFormatError("Section table exceeds SizeOfHeaders")
    require(0, headers_size)

    def file_offset(rva: int, size: int) -> int:
        if rva + size > 0x100000000:
            raise PEFormatError("RVA range overflows")
        if rva < headers_size:
            if rva + size > headers_size:
                raise PEFormatError("RVA range crosses header boundary")
            require(rva, size)
            return rva
        matches = []
        for index in range(section_count):
            section = section_table + index * 40
            virtual_size, virtual, raw_size, raw = read("<IIII", section + 8)
            if virtual <= rva < virtual + max(virtual_size, raw_size):
                displacement = rva - virtual
                if displacement + size > raw_size:
                    raise PEFormatError("Load-config RVA has no file backing")
                require(raw, raw_size)
                matches.append(raw + displacement)
        if len(matches) != 1:
            raise PEFormatError("Unmapped or ambiguous load-config RVA")
        return matches[0]

    rva, directory_size = read("<II", optional + load_config_entry)
    needed = _FLAGS_OFFSET[magic] + 2
    if not rva or directory_size < needed:
        raise PEFormatError("Load-config directory lacks DependentLoadFlags")
    config = file_offset(rva, directory_size)
    structure_size = read("<I", config)[0]
    if structure_size < needed or structure_size > directory_size:
        raise PEFormatError("Invalid load-config structure Size")
    return read("<H", config + _FLAGS_OFFSET[magic])[0]


def require_app_local_loader_flags(image: bytes) -> None:
    flags = dependent_load_flags(image)
    if flags != 0xA00:
        raise PEFormatError(
            f"DependentLoadFlags is 0x{flags:04X}, expected 0x0A00 "
            "(application directory and System32)"
        )
