#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${1:?Usage: audit_linux_runtime.sh <packaged-app-directory>}"
APP_DIR="$(cd "$APP_DIR" && pwd -P)"
REPORT="${GITHUB_WORKSPACE:-$PWD}/linux-runtime-dependency-audit.txt"

: > "$REPORT"
printf 'Linux runtime dependency audit\nPackage: %s\n\n' "$APP_DIR" | tee -a "$REPORT"

if ! command -v readelf >/dev/null 2>&1 || ! command -v ldd >/dev/null 2>&1; then
	echo 'ERROR: readelf and ldd are required for the Linux package audit.' | tee -a "$REPORT"
	exit 2
fi

ELF_COUNT=0
MISSING_COUNT=0
while IFS= read -r -d '' FILE; do
	readelf -h "$FILE" >/dev/null 2>&1 || continue
	ELF_COUNT=$((ELF_COUNT + 1))
	OUTPUT="$(LD_LIBRARY_PATH="$APP_DIR/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" ldd "$FILE" 2>&1 || true)"
	{
		printf '%s\n' "--- ${FILE#"$APP_DIR"/} ---"
		printf '%s\n\n' "$OUTPUT"
	} >> "$REPORT"
	if printf '%s\n' "$OUTPUT" | grep -Eq 'not found|version .+ not found'; then
		MISSING_COUNT=$((MISSING_COUNT + 1))
		# Name the file and its unresolved libraries in the job log too.
		printf 'UNRESOLVED %s:\n' "${FILE#"$APP_DIR"/}"
		printf '%s\n' "$OUTPUT" | grep -E 'not found' | sed 's/^/  /'
	fi
done < <(find "$APP_DIR" -type f -print0)

printf 'ELF files inspected: %s\nELF files with unresolved dependencies: %s\n' \
	"$ELF_COUNT" "$MISSING_COUNT" | tee -a "$REPORT"

if [ "$ELF_COUNT" -eq 0 ]; then
	echo 'ERROR: no ELF binaries or shared libraries were found in the package.' | tee -a "$REPORT"
	exit 2
fi
if [ "$MISSING_COUNT" -ne 0 ]; then
	echo 'ERROR: unresolved shared-library dependencies were found; see this report.' | tee -a "$REPORT"
	exit 1
fi

echo 'All packaged ELF dependencies resolve on the Linux CI host.' | tee -a "$REPORT"
