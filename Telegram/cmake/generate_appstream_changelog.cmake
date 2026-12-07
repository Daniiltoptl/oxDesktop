# This file is part of Telegram Desktop,
# the official desktop application for the Telegram messaging service.
#
# For license and copyright information please follow this link:
# https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL

function(generate_appstream_changelog target_name changelog_path metadata_path)
    find_package(Python3 REQUIRED)

    set(appstream_python ${Python3_EXECUTABLE})
    if(UNIX AND NOT APPLE AND EXISTS "/usr/bin/python3.11")
        # The Rocky build image's Python 3.12 pyexpat is incompatible with its
        # system Expat. Python 3.11 is installed explicitly by that image.
        set(appstream_python "/usr/bin/python3.11")
    endif()

    set(gen_dst ${CMAKE_CURRENT_BINARY_DIR}/gen)
    file(MAKE_DIRECTORY ${gen_dst})

    set(gen_timestamp ${gen_dst}/${target_name}_appstream_changelog.timestamp)
    set(gen_files ${metadata_path})

    add_custom_command(
    OUTPUT
        ${gen_timestamp}
    COMMAND
        # Keep the Python XML parser away from the compiler toolchain libraries.
        ${CMAKE_COMMAND} -E env --unset=LD_LIBRARY_PATH "${appstream_python}"
        ${submodules_loc}/build/changelog2appstream.py
        -c "${changelog_path}"
        -m "${metadata_path}"
        -n 10
    COMMAND
        echo 1> ${gen_timestamp}
    COMMENT "Generating AppStream changelog (${target_name})"
    DEPENDS
        ${submodules_loc}/build/changelog2appstream.py
        ${changelog_path}
        ${metadata_path}
    )
    generate_target(${target_name} appstream_changelog ${gen_timestamp} "${gen_files}" ${gen_dst})
endfunction()
