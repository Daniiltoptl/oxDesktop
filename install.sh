#!/bin/sh
set -eu

# Usage:
#   curl -fsSL https://raw.githubusercontent.com/nanodevmc/oxDesktop/main/install.sh | sh

REPO="nanodevmc/oxDesktop"
PREFIX=""
FORCE_YES=1
PORTABLE=0
SILENT=0

# Parse optional arguments
for arg in "$@"; do
	case "$arg" in
		--prefix=*) PREFIX="${arg#--prefix=}" ;;
		--portable) PORTABLE=1 ;;
		--quiet|-q) SILENT=1 ;;
		-h|--help)
			echo "oxDesktop Universal Installer"
			echo "Usage: install.sh [--prefix=DIR] [--portable] [--quiet]"
			exit 0
			;;
		*) ;;
	esac
done

# Language auto-detection
case "${LANG:-}${LC_ALL:-}" in
	*ru*|*RU*) RU=1 ;;
	*) RU=0 ;;
esac

# Colorized output helpers (disabled in pipes or non-tty)
if [ -t 1 ] && [ "$SILENT" = 0 ]; then
	C_BOLD="\033[1m"
	C_GREEN="\033[32m"
	C_CYAN="\033[36m"
	C_FLAME="\033[38;2;224;58;27m"
	C_RESET="\033[0m"
else
	C_BOLD=""
	C_GREEN=""
	C_CYAN=""
	C_FLAME=""
	C_RESET=""
fi

log_info() {
	if [ "$SILENT" = 0 ]; then
		if [ "$RU" = 1 ]; then
			printf "${C_FLAME}✦${C_RESET} ${C_BOLD}%s${C_RESET}\n" "$2"
		else
			printf "${C_FLAME}✦${C_RESET} ${C_BOLD}%s${C_RESET}\n" "$1"
		fi
	fi
}

log_step() {
	if [ "$SILENT" = 0 ]; then
		if [ "$RU" = 1 ]; then
			printf "  ${C_GREEN}✔${C_RESET} %s\n" "$2"
		else
			printf "  ${C_GREEN}✔${C_RESET} %s\n" "$1"
		fi
	fi
}

log_fail() {
	if [ "$RU" = 1 ]; then
		printf "  \033[31m✖ Ошибка:${C_RESET} %s\n" "$2" >&2
	else
		printf "  \033[31m✖ Error:${C_RESET} %s\n" "$1" >&2
	fi
	exit 1
}

# Fetch utility (curl or wget)
fetch() {
	url="$1"
	out="$2"
	show_progress="${3:-0}"
	if command -v curl >/dev/null 2>&1; then
		if [ "$show_progress" = 1 ] && [ "$SILENT" = 0 ] && [ -t 2 ]; then
			curl -fL --progress-bar "$url" -o "$out"
		else
			curl -fsSL "$url" -o "$out"
		fi
	elif command -v wget >/dev/null 2>&1; then
		if [ "$show_progress" = 1 ] && [ "$SILENT" = 0 ] && [ -t 2 ] \
				&& wget --help 2>&1 | grep -q -- '--show-progress'; then
			wget --show-progress -O "$out" "$url"
		else
			wget -qO "$out" "$url"
		fi
	else
		log_fail "Neither curl nor wget is installed" "Не найдены curl или wget"
	fi
}

log_info "oxDesktop Installer" "Установщик oxDesktop"

# OS and Architecture Detection
OS="$(uname -s 2>/dev/null || echo Unknown)"
ARCH="$(uname -m 2>/dev/null || echo Unknown)"

IS_WIN=0
IS_MAC=0
IS_LINUX=0

case "$OS" in
	Linux*)
		IS_LINUX=1
		[ "$ARCH" = "x86_64" ] || [ "$ARCH" = "amd64" ] || log_fail "Linux builds currently support x86_64 only" "Сборки под Linux поддерживают только x86_64"
		PATTERN='oxDesktop-linux-x64\.[0-9.]*\.tar\.gz'
		[ -n "$PREFIX" ] || PREFIX="${XDG_DATA_HOME:-$HOME/.local/share}/oxDesktop/app"
		DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/oxDesktop"
		;;
	Darwin*)
		IS_MAC=1
		PATTERN='oxDesktop-macos-(arm64|x64)\.[0-9.]*\.zip'
		[ -n "$PREFIX" ] || PREFIX="/Applications"
		DATA_DIR="$HOME/Library/Application Support/oxDesktop"
		;;
	MINGW*|MSYS*|CYGWIN*|Windows_NT)
		IS_WIN=1
		if [ "$PORTABLE" = 1 ]; then
			PATTERN='oxDesktop-portable-x64\.[0-9.]*\.zip'
		else
			PATTERN='oxDesktop-setup-x64\.[0-9.]*\.exe'
		fi
		[ -n "$PREFIX" ] || PREFIX="${LOCALAPPDATA:-$HOME/AppData/Local}/oxDesktop"
		DATA_DIR="$PREFIX"
		;;
	*)
		log_fail "Unsupported operating system: $OS" "Неподдерживаемая операционная система: $OS"
		;;
esac

log_step "Detected: $OS ($ARCH)" "Определено: $OS ($ARCH)"

# Detect currently installed version
INSTALLED_VER=""
if [ "$IS_LINUX" = 1 ]; then
	# Never launch the GUI just to read its version.
	# Read it from files that the installer maintains, in order of preference.
	for _vf in \
		"$PREFIX/version.txt" \
		"$DATA_DIR/version.txt" \
		"$PREFIX/changelog.txt"; do
		if [ -f "$_vf" ]; then
			INSTALLED_VER="$(head -n 1 "$_vf" 2>/dev/null | tr -d '[:space:]' || true)"
			[ -n "$INSTALLED_VER" ] && break
		fi
	done
elif [ "$IS_WIN" = 1 ]; then
	if [ -f "$PREFIX/changelog.txt" ]; then
		INSTALLED_VER="$(head -n 1 "$PREFIX/changelog.txt" 2>/dev/null || true)"
	fi
elif [ "$IS_MAC" = 1 ]; then
	if [ -f "$PREFIX/oxDesktop.app/Contents/Info.plist" ]; then
		INSTALLED_VER="$(defaults read "$PREFIX/oxDesktop.app/Contents/Info.plist" CFBundleShortVersionString 2>/dev/null || true)"
	fi
fi

if [ -n "$INSTALLED_VER" ]; then
	log_step "Current installation: $INSTALLED_VER" "Текущая установленная версия: $INSTALLED_VER"
else
	log_step "Clean install: no previous version detected" "Чистая установка: предыдущая версия не найдена"
fi

# Temporary working directory
TMP="$(mktemp -d 2>/dev/null || mktemp -d -t 'oxd_inst')"
trap 'rm -rf "$TMP"' EXIT INT TERM

log_step "Checking latest release on GitHub..." "Поиск последнего релиза на GitHub..."
RELEASE_JSON="$TMP/release.json"
fetch "https://api.github.com/repos/$REPO/releases/latest" "$RELEASE_JSON" || log_fail "Failed to query GitHub API" "Не удалось получить данные с GitHub API"

# Parse download URL matching pattern
URL="$(grep -E -o "https://[^\"]*($PATTERN)" "$RELEASE_JSON" | head -n 1 || true)"

# Fallback: search assets list
if [ -z "$URL" ]; then
	URL="$(grep -o "\"browser_download_url\": *\"[^\"]*\"" "$RELEASE_JSON" | grep -E -o "https://[^\"]*($PATTERN)" | head -n 1 || true)"
fi

if [ -z "$URL" ]; then
	log_fail "Release asset not found for $OS ($ARCH)" "Файл релиза для $OS ($ARCH) не найден в последнем выпуске"
fi

FILENAME="${URL##*/}"

# Version comparison helpers for downgrade / beta check
parse_ver_nums() {
	v="$1"
	v="${v#oxDesktop}"
	v="${v# }"
	v="${v#v}"
	v="${v#V}"
	v="${v%%-*}"
	v="${v%%_*}"
	v="${v%%(*}"
	v="${v%% *}"
	p1="$(echo "$v" | cut -d. -f1 2>/dev/null || echo 0)"
	p2="$(echo "$v" | cut -d. -f2 2>/dev/null || echo 0)"
	p3="$(echo "$v" | cut -d. -f3 2>/dev/null || echo 0)"
	p4="$(echo "$v" | cut -d. -f4 2>/dev/null || echo 0)"
	case "$p1" in ''|*[!0-9]*) p1=0 ;; esac
	case "$p2" in ''|*[!0-9]*) p2=0 ;; esac
	case "$p3" in ''|*[!0-9]*) p3=0 ;; esac
	case "$p4" in ''|*[!0-9]*) p4=0 ;; esac
	echo "$p1 $p2 $p3 $p4"
}

is_ver_greater() {
	v1_nums="$(parse_ver_nums "$1")"
	v2_nums="$(parse_ver_nums "$2")"
	set -- $v1_nums $v2_nums
	if [ "$1" -gt "$5" ]; then return 0; elif [ "$1" -lt "$5" ]; then return 1; fi
	if [ "$2" -gt "$6" ]; then return 0; elif [ "$2" -lt "$6" ]; then return 1; fi
	if [ "$3" -gt "$7" ]; then return 0; elif [ "$3" -lt "$7" ]; then return 1; fi
	if [ "$4" -gt "$8" ]; then return 0; elif [ "$4" -lt "$8" ]; then return 1; fi
	return 1
}

# Check downgrade / pre-release conflict
if [ -n "$INSTALLED_VER" ]; then
	REL_TAG="$(grep -m 1 '"tag_name":' "$RELEASE_JSON" 2>/dev/null | sed -E 's/.*"tag_name":[[:space:]]*"([^"]+)".*/\1/' || true)"
	TARGET_LABEL="${REL_TAG:-$FILENAME}"
	IS_DOWNGRADE=0
	case "$INSTALLED_VER" in
		*[bB][eE][tT][aA]*|*[dD][eE][vV]*|*[aA][lL][pP][hH][aA]*|*[pP][rR][eE][vV][iI][eE][wW]*|*[rR][cC]*)
			if ! is_ver_greater "$TARGET_LABEL" "$INSTALLED_VER"; then
				IS_DOWNGRADE=1
			fi
			;;
		*)
			if is_ver_greater "$INSTALLED_VER" "$TARGET_LABEL"; then
				IS_DOWNGRADE=1
			fi
			;;
	esac

	if [ "$IS_DOWNGRADE" = 1 ] && [ "$SILENT" = 0 ]; then
		if [ "$RU" = 1 ]; then
			printf "Обнаружена более новая или предварительная (бета/dev) версия oxDesktop (%s).\nВы действительно хотите установить версию %s? [Y/N Д/Н]: " "$INSTALLED_VER" "$TARGET_LABEL"
		else
			printf "A newer or pre-release (beta/dev) version of oxDesktop is installed (%s).\nDo you really want to install version %s? [Y/N D/N]: " "$INSTALLED_VER" "$TARGET_LABEL"
		fi
		if [ -t 0 ]; then
			read -r answer || answer=""
		elif [ -r /dev/tty ]; then
			read -r answer < /dev/tty || answer=""
		else
			# No controlling terminal (e.g. `curl | sh`): cannot prompt.
			log_fail "Non-interactive shell cannot confirm downgrade; re-run with --quiet to proceed" \
				"Неинтерактивный shell не может подтвердить понижение версии; запустите с --quiet"
		fi
		case "$answer" in
			[yY]|[yY][eE][sS]|[дД]|[дД][аА])
				;;
			*)
				if [ "$RU" = 1 ]; then
					printf "Установка отменена пользователем.\n"
				else
					printf "Installation canceled by user.\n"
				fi
				exit 0
				;;
		esac
	fi
fi

log_step "Downloading $FILENAME..." "Загрузка $FILENAME..."
PKG_FILE="$TMP/$FILENAME"
fetch "$URL" "$PKG_FILE" 1

# Installation procedure per OS
if [ "$IS_LINUX" = 1 ]; then
	log_step "Extracting Linux package..." "Распаковка пакета Linux..."
	mkdir -p "$TMP/unpack"
	tar -xzf "$PKG_FILE" -C "$TMP/unpack"

	APP_BIN_SRC="$(find "$TMP/unpack" -type f \( -name oxDesktop-bin -o -name oxDesktop -o -name exDesktop \) -perm /111 -print | head -n 1)"
	[ -n "$APP_BIN_SRC" ] && [ -s "$APP_BIN_SRC" ] \
		|| log_fail "Package archive is damaged or missing binary" "Архив повреждён или не содержит исполняемого файла"
	APP_SRC="$(dirname "$APP_BIN_SRC")"
	APP_NAME=""
	for _bin in oxDesktop-bin oxDesktop exDesktop; do
		_candidate="$APP_SRC/$_bin"
		if [ -f "$_candidate" ] && [ ! -L "$_candidate" ] && [ -s "$_candidate" ] && [ -x "$_candidate" ]; then
			if head -c 2 "$_candidate" | grep -q '^#!'; then
				continue
			fi
			APP_NAME="$_bin"
			break
		fi
	done
	[ -n "$APP_NAME" ] || log_fail "Client binary missing from package" "В пакете нет исполняемого файла клиента"

	case "$PREFIX" in
		/*) ;;
		*) PREFIX="$PWD/$PREFIX" ;;
	esac
	PREFIX="${PREFIX%/}"
	case "$PREFIX" in
		""|*/.|*/..) log_fail "Invalid install path" "Недопустимый путь установки" ;;
	esac
	mkdir -p "$(dirname "$PREFIX")"
	PARENT="$(CDPATH= cd -- "$(dirname "$PREFIX")" && pwd -P)"
	PREFIX="$PARENT/$(basename "$PREFIX")"
	if printf '%s' "$PREFIX$HOME" | LC_ALL=C grep -q '[[:cntrl:]]' || [ "$(printf '%s' "$PREFIX$HOME" | wc -l)" -gt 0 ]; then
		log_fail "Invalid install path" "Недопустимый путь установки"
	fi
	[ "$PREFIX" != "$(CDPATH= cd -- "$HOME" && pwd -P)" ] \
		|| log_fail "Cannot replace your home directory" "Нельзя заменять домашний каталог"
	if [ -e "$PREFIX" ] || [ -L "$PREFIX" ]; then
		[ ! -L "$PREFIX" ] && [ -d "$PREFIX" ] && [ -f "$PREFIX/version.txt" ] \
			&& { [ -x "$PREFIX/oxDesktop" ] || [ -x "$PREFIX/oxDesktop-bin" ] || [ -x "$PREFIX/exDesktop" ]; } \
			|| log_fail "Install path is not managed by oxDesktop: $PREFIX" "Каталог установки не принадлежит oxDesktop: $PREFIX"
	fi

	# Prepare everything on the target volume before moving a working installation.
	INSTALL_DIR="$PREFIX"
	STAGE="$(mktemp -d "$PARENT/.oxDesktop-stage.XXXXXXXX")"
	PREFIX="$STAGE/new"
	COMMITTED=0
	cleanup_linux() {
		result=$?
		trap - EXIT INT TERM
		set +e
		for _slot in icon mime desktop launcher; do
			[ -f "$STAGE/$_slot" ] || continue
			_work="$(cat "$STAGE/$_slot")"
			[ -n "$_work" ] && [ -f "$_work/dest" ] || continue
			_dest="$(cat "$_work/dest")"
			[ -n "$_dest" ] || continue
			if [ "$COMMITTED" = 0 ]; then
				if [ -f "$_work/old" ]; then
					if [ ! "$_work/old" -ef "$_dest" ] && ! mv -T "$_work/old" "$_dest"; then
						printf 'Restore %s from %s\n' "$_dest" "$_work/old" >&2
						continue
					fi
				elif [ -f "$_work/created" ] && [ ! -e "$_work/new" ]; then
					rm -f "$_dest"
				fi
			fi
			rm -f "$_work/old" "$_work/new" "$_work/created" "$_work/dest" "$STAGE/$_slot"
			rmdir "$_work"
		done
		if [ "$COMMITTED" = 0 ]; then
			if [ -d "$STAGE/previous" ]; then
				if [ ! -d "$STAGE/new" ] && [ -d "$INSTALL_DIR" ]; then
					mv -T "$INSTALL_DIR" "$STAGE/new"
				fi
				if ! mv -T "$STAGE/previous" "$INSTALL_DIR"; then
					printf 'Restore the previous installation from %s\n' "$STAGE/previous" >&2
				fi
			elif [ ! -d "$STAGE/new" ] && [ -f "$STAGE/publishing" ]; then
				mv -T "$INSTALL_DIR" "$STAGE/new"
			fi
		fi
		rm -rf "$STAGE/new" "$TMP"
		rm -f "$STAGE/publishing"
		rmdir "$STAGE" 2>/dev/null || true
		exit "$result"
	}
	trap cleanup_linux EXIT
	trap 'exit 1' INT TERM
	mv "$APP_SRC" "$PREFIX"
	if [ -d "$TMP/unpack/ocr" ] && [ ! -e "$PREFIX/ocr" ]; then
		mv "$TMP/unpack/ocr" "$PREFIX/ocr"
	fi
	for _dir in tdata profiles old_logs TelegramForcePortable; do
		if [ -d "$INSTALL_DIR/$_dir" ] && [ ! -L "$INSTALL_DIR/$_dir" ]; then
			[ ! -e "$PREFIX/$_dir" ] && [ ! -L "$PREFIX/$_dir" ] \
				|| log_fail "Package conflicts with user data" "Конфликт пакета с данными пользователя"
			cp -a "$INSTALL_DIR/$_dir" "$PREFIX/$_dir"
		fi
	done

	# Persist version for future upgrade checks (no GUI invocation needed)
	NEW_VER="${FILENAME#oxDesktop-linux-x64.}"
	NEW_VER="${NEW_VER%.tar.gz}"
	[ ! -L "$PREFIX/version.txt" ] && [ ! -L "$PREFIX/lib" ] \
		|| log_fail "Package contains an unsafe link" "Недопустимая ссылка в пакете"
	[ -n "$NEW_VER" ] || NEW_VER="unknown"
	printf '%s\n' "$NEW_VER" > "$PREFIX/version.txt"
	
	# --- OpenSSL 1.1 compatibility for bundled Python 3.11 ---
	# Older builds of oxDesktop link bundled Python against libcrypto.so.1.1,
	# which is absent on modern distros (Linux Mint 22, Ubuntu 24.04, Fedora 40+, etc.).
	if [ -f "$PREFIX/lib/libpython3.11.so.1.0" ]; then
		# Is libcrypto.so.1.1 already available on the system or inside app/lib?
		OSSL_PRESENT=0
		if [ -f "$PREFIX/lib/libcrypto.so.1.1" ]; then
			OSSL_PRESENT=1
		elif command -v ldconfig >/dev/null 2>&1 && ldconfig -p 2>/dev/null | grep -q 'libcrypto\.so\.1\.1'; then
			OSSL_PRESENT=1
		elif find /usr/lib /lib /usr/lib64 -maxdepth 3 -name 'libcrypto.so.1.1' 2>/dev/null | grep -q .; then
			OSSL_PRESENT=1
		fi

		if [ "$OSSL_PRESENT" = 0 ]; then
			log_step "Bundling OpenSSL 1.1 compatibility libs..." "Установка библиотек совместимости OpenSSL 1.1..."

			OSSL_TMP="$TMP/openssl"
			mkdir -p "$OSSL_TMP/extract"
			OSSL_DEB="$OSSL_TMP/libssl1.1.deb"

			# Try primary archive first, then the NZ mirror
			if ! fetch "https://archive.ubuntu.com/ubuntu/pool/main/o/openssl/libssl1.1_1.1.1f-1ubuntu2_amd64.deb" "$OSSL_DEB" 2>/dev/null; then
				fetch "https://nz2.archive.ubuntu.com/ubuntu/pool/main/o/openssl/libssl1.1_1.1.1f-1ubuntu2_amd64.deb" "$OSSL_DEB" \
					|| log_fail "Failed to download OpenSSL 1.1 compatibility libs" "Не удалось скачать библиотеки совместимости OpenSSL 1.1"
			fi

			# Extract without installing the package system-wide
			if command -v dpkg-deb >/dev/null 2>&1; then
				dpkg-deb -x "$OSSL_DEB" "$OSSL_TMP/extract"
			elif command -v ar >/dev/null 2>&1 && command -v tar >/dev/null 2>&1; then
				(cd "$OSSL_TMP/extract" && ar x "$OSSL_DEB" && tar -xf data.tar.* 2>/dev/null) \
					|| log_fail "Failed to extract libssl1.1 package" "Не удалось распаковать пакет libssl1.1"
			else
				log_fail "Neither dpkg-deb nor ar is installed" "Не найдены ни dpkg-deb, ни ar"
			fi

			for _lib in libcrypto.so.1.1 libssl.so.1.1; do
				for _path in \
					"$OSSL_TMP/extract/usr/lib/x86_64-linux-gnu/$_lib" \
					"$OSSL_TMP/extract/usr/lib/$_lib" \
					"$OSSL_TMP/extract/lib/x86_64-linux-gnu/$_lib"; do
					if [ -f "$_path" ]; then
						cp -f "$_path" "$PREFIX/lib/"
						break
					fi
				done
			done

			if [ -f "$PREFIX/lib/libcrypto.so.1.1" ] && [ -f "$PREFIX/lib/libssl.so.1.1" ]; then
				log_step "OpenSSL 1.1 libs installed into app/lib" "Библиотеки OpenSSL 1.1 установлены в app/lib"
			else
				log_fail "OpenSSL 1.1 libs not found after extraction" "После распаковки библиотеки OpenSSL 1.1 не найдены"
			fi
		fi
	fi
	# --- end OpenSSL 1.1 compatibility ---
	
	# Stage launchers first. Use a quoted literal so a custom prefix stays data.
	mkdir -p "$HOME/.local/bin"
	LAUNCHER="$HOME/.local/bin/oxdesktop"
	QUOTED_PREFIX="$(printf '%s' "$INSTALL_DIR" | sed "s/'/'\\\\''/g")"
	cat > "$TMP/launcher" <<EOF
#!/bin/sh
APP='$QUOTED_PREFIX'
export LD_LIBRARY_PATH="\$APP/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
if [ -d "\$APP/python311" ]; then
	export PYTHONHOME="\$APP/python311"
fi
exec "\$APP/$APP_NAME" "\$@"
EOF
	chmod +x "$TMP/launcher"
	BIN_PATH="$(printf '%s' "$LAUNCHER" | sed 's/["$`\\]/\\&/g; s/\\/\\\\/g; s/%/%%/g')"

	# Desktop entry and MIME integration
	APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
	ICONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
	MIME_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/mime/packages"
	mkdir -p "$APPS_DIR" "$ICONS_DIR" "$MIME_DIR"

	ICON_SRC="$PREFIX/oxDesktop.png"
	[ -f "$ICON_SRC" ] || ICON_SRC="$PREFIX/exDesktop.png"
	if [ -f "$ICON_SRC" ]; then
		cp -f "$ICON_SRC" "$TMP/oxdesktop.png"
	fi

	cat > "$TMP/oxdesktop.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=oxDesktop
Comment=Aero Delta Telegram Client
Exec="$BIN_PATH" -- %u
Icon=oxdesktop
Terminal=false
Categories=Network;InstantMessaging;Chat;
MimeType=x-scheme-handler/tg;application/x-oxdesktop-plugin;
StartupWMClass=oxDesktop
EOF

	cat > "$TMP/oxdesktop-plugin.xml" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="application/x-oxdesktop-plugin">
    <comment>oxDesktop Plugin</comment>
    <glob pattern="*.plugin"/>
  </mime-type>
</mime-info>
EOF

	publish_file() {
		_source="$1"
		_dest="$2"
		_slot="$3"
		if [ -L "$_dest" ] || { [ -e "$_dest" ] && [ ! -f "$_dest" ]; }; then
			log_fail "Cannot replace $_dest" "Не удалось заменить $_dest"
		fi
		_work="$(mktemp -d "$(dirname "$_dest")/.oxDesktop.XXXXXXXX")"
		printf '%s\n' "$_work" > "$STAGE/$_slot"
		printf '%s\n' "$_dest" > "$_work/dest"
		cp -p "$_source" "$_work/new"
		if [ -e "$_dest" ]; then
			ln "$_dest" "$_work/old"
		else
			touch "$_work/created"
		fi
		mv -T "$_work/new" "$_dest"
	}

	if [ -e "$INSTALL_DIR" ]; then
		mv -T "$INSTALL_DIR" "$STAGE/previous"
	fi
	touch "$STAGE/publishing"
	mv -T "$PREFIX" "$INSTALL_DIR"
	PREFIX="$INSTALL_DIR"
	publish_file "$TMP/launcher" "$LAUNCHER" launcher
	publish_file "$TMP/oxdesktop.desktop" "$APPS_DIR/oxdesktop.desktop" desktop
	publish_file "$TMP/oxdesktop-plugin.xml" "$MIME_DIR/oxdesktop-plugin.xml" mime
	if [ -f "$TMP/oxdesktop.png" ]; then
		publish_file "$TMP/oxdesktop.png" "$ICONS_DIR/oxdesktop.png" icon
	fi
	BACKUP_DIR=""
	if [ -d "$STAGE/previous" ]; then
		BACKUP_DIR="$(mktemp -d "$PARENT/.oxDesktop-backup.XXXXXXXX")"
		mv -T "$STAGE/previous" "$BACKUP_DIR/app"
	fi
	COMMITTED=1
	if [ -n "$BACKUP_DIR" ]; then
		log_step "Previous installation saved in $BACKUP_DIR/app" "Предыдущая установка сохранена в $BACKUP_DIR/app"
	fi

	command -v update-mime-database >/dev/null 2>&1 && update-mime-database "${XDG_DATA_HOME:-$HOME/.local/share}/mime" >/dev/null 2>&1 || true
	command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true

	log_step "Installation complete!" "Установка успешно завершена!"
	if [ "$RU" = 1 ]; then
		printf "\n${C_BOLD}▶ Запуск:${C_RESET} ${C_CYAN}oxdesktop${C_RESET} (установлен в $PREFIX)\n\n"
	else
		printf "\n${C_BOLD}▶ Run:${C_RESET} ${C_CYAN}oxdesktop${C_RESET} (installed to $PREFIX)\n\n"
	fi

elif [ "$IS_MAC" = 1 ]; then
	log_step "Extracting macOS bundle..." "Распаковка пакета macOS..."
	command -v ditto >/dev/null 2>&1 || log_fail "ditto utility is required on macOS" "Не найдена утилита ditto"

	mkdir -p "$TMP/unpack"
	ditto -x -k "$PKG_FILE" "$TMP/unpack"

	APP_SRC="$(find "$TMP/unpack" -maxdepth 2 -name "*Desktop.app" | head -n 1)"
	[ -d "$APP_SRC" ] || log_fail "macOS bundle not found in archive" "Бандл приложения не найден в архиве"

	if [ ! -w "$PREFIX" ]; then
		PREFIX="$HOME/Applications"
		mkdir -p "$PREFIX"
	fi
	mkdir -p "$PREFIX"
	PREFIX="$(CDPATH= cd -- "$PREFIX" && pwd -P)" \
		|| log_fail "Could not resolve installation directory" "Не удалось определить каталог установки"
	TARGET="$PREFIX/oxDesktop.app"

	PREVIOUS_APP=""
	if [ -e "$TARGET" ] || [ -L "$TARGET" ]; then
		[ ! -L "$TARGET" ] && [ -d "$TARGET" ] && [ -f "$TARGET/Contents/Info.plist" ] \
			|| log_fail "Refusing to replace a non-app path: $TARGET" "Отказ заменять путь, который не является установленным приложением: $TARGET"
		PREVIOUS_APP="$TMP/previous-oxDesktop.app"
		mv "$TARGET" "$PREVIOUS_APP" \
			|| log_fail "Could not preserve the previous app bundle" "Не удалось сохранить предыдущий пакет приложения"
	fi
	if ! ditto "$APP_SRC" "$TARGET"; then
		if [ -n "$PREVIOUS_APP" ]; then
			rm -rf "$TARGET"
			mv "$PREVIOUS_APP" "$TARGET" || true
		fi
		log_fail "Failed to copy the macOS app bundle" "Не удалось скопировать пакет приложения macOS"
	fi
	xattr -dr com.apple.quarantine "$TARGET" 2>/dev/null || true

	log_step "Installation complete!" "Установка успешно завершена!"
	if [ "$RU" = 1 ]; then
		printf "\n${C_BOLD}▶ Приложение установлено в:${C_RESET} ${C_CYAN}$TARGET${C_RESET}\n\n"
	else
		printf "\n${C_BOLD}▶ Application installed to:${C_RESET} ${C_CYAN}$TARGET${C_RESET}\n\n"
	fi

elif [ "$IS_WIN" = 1 ]; then
	if [ "$PORTABLE" = 1 ]; then
		log_step "Extracting Windows portable..." "Распаковка Windows portable..."
		mkdir -p "$PREFIX"
		if command -v unzip >/dev/null 2>&1; then
			unzip -q -o "$PKG_FILE" -d "$PREFIX"
		elif command -v 7z >/dev/null 2>&1; then
			7z x -y -o"$PREFIX" "$PKG_FILE" >/dev/null
		else
			log_fail "unzip or 7z is required to extract the Windows portable archive" "Для распаковки архива Windows portable требуется unzip или 7z"
		fi
		[ -f "$PREFIX/oxDesktop.exe" ] || log_fail "Portable archive did not contain oxDesktop.exe" "В архиве portable не найден oxDesktop.exe"
		log_step "Installed to $PREFIX" "Установлено в $PREFIX"
		if [ "$RU" = 1 ]; then
			printf "\n${C_BOLD}▶ Готово:${C_RESET} ${C_CYAN}$PREFIX/oxDesktop.exe${C_RESET}\n\n"
		else
			printf "\n${C_BOLD}▶ Ready:${C_RESET} ${C_CYAN}$PREFIX/oxDesktop.exe${C_RESET}\n\n"
		fi
	else
		log_step "Launching Windows silent installer..." "Запуск тихого установщика Windows..."
		chmod +x "$PKG_FILE" 2>/dev/null || true
		cmd.exe /c start "" /wait "$PKG_FILE" /SILENT /NORESTART /SP-
		log_step "Installation complete!" "Установка завершена!"
	fi
fi
