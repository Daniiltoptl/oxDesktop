#!/bin/bash
set -e

cd Telegram
./configure.sh "$@"
# KEEP_GOING=1 lets ninja report every failing translation unit in one
# run instead of stopping at the first; the exit status still fails.
unset CCACHE_DISABLE
build() {
	cmake --build ../out --config "${CONFIG:-Release}" ${KEEP_GOING:+-- -k 0}
}
if build; then
	exit 0
fi

# A damaged ccache entry (for example from a cancelled run whose cache was
# still saved) is restored as a non-ELF object, and ld then fails with
# "file format not recognized". Drop such objects and compile them again,
# bypassing and overwriting their cache entries.
bad=0
while IFS= read -r -d '' object; do
	if [ "$(head -c 4 "$object" | od -An -tx1 | tr -d ' \n')" != "7f454c46" ]; then
		echo "Removing damaged object: $object"
		rm -f "$object"
		bad=$((bad + 1))
	fi
done < <(find ../out -name '*.o' -type f -print0)
if [ "$bad" -eq 0 ]; then
	exit 1
fi
echo "Rebuilding $bad damaged object(s) without the compiler cache."
CCACHE_RECACHE=1 build
