#!/usr/bin/env bash
#
# install-burrow.sh - Install, update, repair or uninstall Burrow on Linux and macOS using uv.
#
#   - Offers to install uv (official installer) if it is missing.
#   - Installs Burrow from your Artifactory PyPI index.
#   - Creates an application-menu entry (Linux .desktop file, macOS .command launcher),
#     and optionally a Desktop shortcut.
#   - Re-running on a machine that already has Burrow shows a menu
#     (update, reinstall, repair shortcut, uninstall).
#   - All tool output goes to a log file; the console shows clean numbered steps.
#
# Works with the bash 3.2 that ships with macOS.
#
# The Artifactory index is a constant (BURROW_INDEX_URL, below). Users are never asked for it.
#
# Run from a file:
#   ./install-burrow.sh
#
# Run straight from a URL:
#   curl -fsSL https://example.gitlab.io/project/install-burrow.sh | bash

INSTALLER_VERSION="1.0.0"

# ---------------------------------------------------------------------------
# CONFIGURATION - edit before publishing this script
# ---------------------------------------------------------------------------
# The Artifactory PyPI index Burrow is installed from (HTTPS, ending in /simple).
BURROW_INDEX_URL="https://artifactory.example.com/artifactory/api/pypi/pypi-local/simple"

usage() {
  cat <<'EOF'
Usage: install-burrow.sh [options]

Actions (default is install, or update/menu if Burrow is already installed):
  --shortcut-only          Only (re)create the shortcut for an existing Burrow install
  --uninstall              Remove Burrow, its shortcuts and the installer's saved settings

Options:
  -y, --yes                Answer yes to every prompt (unattended mode)
  -q, --quiet              Suppress the title card and progress output (errors still shown)
  --install-uv             Install uv without asking if it is missing
  --no-shortcut            Do not create an application-menu entry
  --desktop-shortcut       Also create a Desktop shortcut
  --launch                 Launch Burrow when the installer finishes
  --uv-version VERSION     Pin the uv installer to a specific uv version, e.g. 0.5.0
  --uv-installer-url URL   Use a mirrored uv install.sh instead of astral.sh
  --log-path PATH          Override the log file location
  -h, --help               Show this help
EOF
}

# ----------------------------------------------------------------------------
# Defaults and argument parsing
# ----------------------------------------------------------------------------

SHORTCUT_ONLY=0
UNINSTALL=0
YES=0
QUIET=0
INSTALL_UV=0
NO_SHORTCUT=0
DESKTOP_SHORTCUT=0
LAUNCH=0
UV_VERSION=""
UV_INSTALLER_URL=""
LOG_PATH=""

arg_error() {
  printf 'Error: %s\n\n' "$1" >&2
  usage >&2
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --shortcut-only)     SHORTCUT_ONLY=1; shift ;;
    --uninstall)         UNINSTALL=1; shift ;;
    -y|--yes)            YES=1; shift ;;
    -q|--quiet)          QUIET=1; shift ;;
    --install-uv)        INSTALL_UV=1; shift ;;
    --no-shortcut)       NO_SHORTCUT=1; shift ;;
    --desktop-shortcut)  DESKTOP_SHORTCUT=1; shift ;;
    --launch)            LAUNCH=1; shift ;;
    --uv-version)        [ $# -ge 2 ] || arg_error "--uv-version needs a value"; UV_VERSION="$2"; shift 2 ;;
    --uv-version=*)      UV_VERSION="${1#*=}"; shift ;;
    --uv-installer-url)  [ $# -ge 2 ] || arg_error "--uv-installer-url needs a value"; UV_INSTALLER_URL="$2"; shift 2 ;;
    --uv-installer-url=*) UV_INSTALLER_URL="${1#*=}"; shift ;;
    --log-path)          [ $# -ge 2 ] || arg_error "--log-path needs a value"; LOG_PATH="$2"; shift 2 ;;
    --log-path=*)        LOG_PATH="${1#*=}"; shift ;;
    -h|--help)           usage; exit 0 ;;
    *)                   arg_error "Unknown option: $1" ;;
  esac
done

if [ "$SHORTCUT_ONLY" = 1 ] && [ "$UNINSTALL" = 1 ]; then
  arg_error "--shortcut-only and --uninstall cannot be used together"
fi

# ----------------------------------------------------------------------------
# State
# ----------------------------------------------------------------------------

STEP_N=0
STEP_TOTAL=0
STEP_OPEN=0
SHOW_SPIN=0
LAST_ERR_LINES=""
LAST_STDOUT=""
LAST_STDERR=""
LAST_RC=0
UV=""
LOG_FILE=""
TMP_FILES=""
SPIN_PID=""

# Interactivity: prompts are read from /dev/tty so they still work with `curl | bash`.
INTERACTIVE=0
if ( : </dev/tty ) 2>/dev/null; then INTERACTIVE=1; fi
OUT_TTY=0
if [ -t 1 ]; then OUT_TTY=1; fi
FANCY=0
if [ "$INTERACTIVE" = 1 ] && [ "$OUT_TTY" = 1 ] && [ "$QUIET" = 0 ]; then FANCY=1; fi

if [ "$OUT_TTY" = 1 ] && [ -z "${NO_COLOR:-}" ]; then
  C_RED=$'\033[31m'; C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'; C_CYAN=$'\033[36m'
  C_GRAY=$'\033[90m'; C_WHITE=$'\033[97m'; C_RESET=$'\033[0m'
else
  C_RED=""; C_GREEN=""; C_YELLOW=""; C_CYAN=""; C_GRAY=""; C_WHITE=""; C_RESET=""
fi

OS_NAME="$(uname -s 2>/dev/null)"

# ----------------------------------------------------------------------------
# Output helpers
# ----------------------------------------------------------------------------

# ui COLOR TEXT   - printed unless --quiet
ui() {
  [ "$QUIET" = 1 ] && return 0
  printf '%s%s%s\n' "$1" "$2" "$C_RESET"
}

# err COLOR TEXT  - always printed
err() {
  printf '%s%s%s\n' "$1" "$2" "$C_RESET"
}

blank() { [ "$QUIET" = 1 ] || printf '\n'; }

log() {
  [ -n "$LOG_FILE" ] || return 0
  printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >>"$LOG_FILE" 2>/dev/null || true
}

# Pixel-art logo, traced from the Burrow CLI: 57 columns x 8 pixel rows.
# . = empty, X = body (peach-to-orange gradient, top to bottom), S = dark shade.
LOGO_ROWS=(
  "...XXXXX.......XXXXX..XX..XX.XXXXX..XXXXX...XXXX..XX...XX"
  ".XXSSSSSXX.....XXSSXX.XX..XX.XXSSXX.XXSSXX.XXSSXX.XX...XX"
  "XXSXXXXXSXX....XX..XX.XX..XX.XX..XX.XX..XX.XX..XX.XX...XX"
  "XX.SSSSS.XX....XXXXXS.XX..XX.XXXXXS.XXXXXS.XX..XX.XX.X.XX"
  "XX.XXXXX.XX....XXSSXX.XX..XX.XXSXX..XXSXX..XX..XX.XXXXXXX"
  "XX.SSSSS.XX....XX..XX.XX..XX.XX.SXX.XX.SXX.XX..XX.XXXSXXX"
  "XX.XXXXX.XX....XXXXXS.SXXXXS.XX..XX.XX..XX.SXXXXS.XXS.SXX"
  "SS.SSSSS.SS....SSSSS...SSSS..SS..SS.SS..SS..SSSS..SS...SS"
)
LOGO_RGB=("250;199;143" "249;195;136" "249;191;129" "249;188;122" "248;184;115" "248;180;108" "248;177;101")
LOGO_IDX=(216 216 216 216 215 215 215)      # 256-colour fallbacks
LOGO_SHADOW_RGB="166;121;73"
LOGO_SHADOW_IDX=137

utf8_locale() {
  case "${LC_ALL:-${LC_CTYPE:-${LANG:-}}}" in
    *[Uu][Tt][Ff]-8*|*[Uu][Tt][Ff]8*) return 0 ;;
  esac
  return 1
}

# logo_color ROW CHAR KIND(38|48) -> sets LOGO_CODE to an escape sequence
logo_color() {
  local row="$1" ch="$2" kind="$3" rgb idx
  if [ "$ch" = S ] || [ "$row" -ge 7 ]; then
    rgb="$LOGO_SHADOW_RGB"; idx="$LOGO_SHADOW_IDX"
  else
    rgb="${LOGO_RGB[$row]}"; idx="${LOGO_IDX[$row]}"
  fi
  if [ "$LOGO_TRUECOLOR" = 1 ]; then
    LOGO_CODE=$'\033'"[${kind};2;${rgb}m"
  else
    LOGO_CODE=$'\033'"[${kind};5;${idx}m"
  fi
}

# Draws the logo with half-block characters (two pixel rows per text line).
# Returns 1, drawing nothing, if the terminal is too narrow or not UTF-8.
draw_logo() {
  local cols="${COLUMNS:-}"
  [ -n "$cols" ] || cols="$(tput cols 2>/dev/null || echo 80)"
  [ "$cols" -ge 60 ] 2>/dev/null || return 1
  utf8_locale || return 1

  LOGO_TRUECOLOR=0
  case "${COLORTERM:-}" in truecolor|24bit) LOGO_TRUECOLOR=1 ;; esac
  case "${TERM_PROGRAM:-}" in iTerm.app|vscode|WezTerm) LOGO_TRUECOLOR=1 ;; esac
  [ -n "${WT_SESSION:-}" ] && LOGO_TRUECOLOR=1

  local line c t b tc bc glyph out state want fg_row fg_ch bg_row bg_ch top_row bot_row width
  local FULL='█' UPPER='▀' LOWER='▄' esc=$'\033'

  for line in 0 1 2 3; do
    top_row=$((line * 2)); bot_row=$((line * 2 + 1))
    t="${LOGO_ROWS[$top_row]}"
    b="${LOGO_ROWS[$bot_row]}"
    width=${#t}
    out="  "; state=""; c=0
    while [ "$c" -lt "$width" ]; do
      tc="${t:$c:1}"; bc="${b:$c:1}"
      glyph=" "; fg_row=-1; bg_row=-1
      if [ "$tc" = . ] && [ "$bc" = . ]; then :
      elif [ "$tc" = . ]; then glyph="$LOWER"; fg_row=$bot_row; fg_ch="$bc"
      elif [ "$bc" = . ]; then glyph="$UPPER"; fg_row=$top_row; fg_ch="$tc"
      else glyph="$UPPER"; fg_row=$top_row; fg_ch="$tc"; bg_row=$bot_row; bg_ch="$bc"
      fi

      if [ -n "$C_RESET" ]; then
        if [ "$fg_row" -ge 0 ]; then
          logo_color "$fg_row" "$fg_ch" 38; want="$LOGO_CODE"
          if [ "$bg_row" -ge 0 ]; then logo_color "$bg_row" "$bg_ch" 48; want="$want$LOGO_CODE"
          else want="$want${esc}[49m"; fi
        else
          want="${esc}[0m"
        fi
        if [ "$want" != "$state" ]; then out="$out$want"; state="$want"; fi
      elif [ "$bg_row" -ge 0 ]; then
        glyph="$FULL"   # no colour available: draw solid
      fi
      out="$out$glyph"
      c=$((c + 1))
    done
    printf '%s%s\n' "$out" "$C_RESET"
  done
  return 0
}

banner() {
  [ "$QUIET" = 1 ] && return 0
  [ "$OUT_TTY" = 1 ] || return 0
  printf '\n'
  if ! draw_logo; then
    printf '  %sBURROW%s\n' "$C_YELLOW" "$C_RESET"
  fi
  printf '\n'
  printf '  %sA %sTransmax%s Developer Tool%s\n' "$C_GRAY" "$C_CYAN" "$C_GRAY" "$C_RESET"
  printf '\n'
  printf '  %sRabbitMQ terminal workspace%s\n' "$C_GRAY" "$C_RESET"
  printf '  %sInstaller v%s%s\n' "$C_GRAY" "$INSTALLER_VERSION" "$C_RESET"
  printf '\n'
}

step() {
  STEP_N=$((STEP_N + 1))
  [ "$QUIET" = 1 ] && return 0
  STEP_OPEN=1
  SHOW_SPIN=$FANCY
  printf '  %s[%d/%d]%s %s%-40s%s' "$C_GRAY" "$STEP_N" "$STEP_TOTAL" "$C_RESET" "$C_WHITE" "$1" "$C_RESET"
}

step_done() {
  SHOW_SPIN=0
  [ "$QUIET" = 1 ] && return 0
  STEP_OPEN=0
  printf '%s%s%s\n' "$C_GREEN" "${1:-done}" "$C_RESET"
}

# ----------------------------------------------------------------------------
# Cleanup, cancel and failure
# ----------------------------------------------------------------------------

cleanup() {
  if [ -n "$SPIN_PID" ]; then kill "$SPIN_PID" 2>/dev/null; fi
  local f
  for f in $TMP_FILES; do rm -f "$f" 2>/dev/null; done
}
trap cleanup EXIT
trap 'cleanup; printf "\n"; exit 130' INT TERM

cancel() {
  printf '\n'
  err "$C_YELLOW" "  Cancelled. No changes were made."
  exit 0
}

first_line() { awk 'NF { print; exit }'; }
last_line()  { awk 'NF { l = $0 } END { print l }'; }

error_hint() {
  local text="$1 $LAST_ERR_LINES"
  if printf '%s' "$text" | grep -Eiq 'certificate|ssl|tls|cert_'; then
    echo "A corporate proxy may be intercepting HTTPS. Make sure your company root certificate is installed in the system trust store."
  elif printf '%s' "$text" | grep -Eiq '401|403|unauthorized|forbidden|authenticat'; then
    echo "The index rejected the request. Check that you have access to this Artifactory repository."
  elif printf '%s' "$text" | grep -Eiq 'reach|timed out|timeout|resolve|connect|network|dns|download'; then
    echo "Check your network or VPN connection and any proxy settings, then try again."
  elif printf '%s' "$text" | grep -Eiq 'not found|no solution found|no matching'; then
    echo "Burrow may not be published to that index. Check the index URL."
  fi
}

die() {
  local msg="$*"
  [ "$STEP_OPEN" = 1 ] && printf '%sfailed%s\n' "$C_RED" "$C_RESET"
  printf '\n'
  err "$C_RED" "  Something went wrong."
  err "$C_RED" "  $msg"

  local hint
  hint="$(error_hint "$msg")"
  if [ -n "$hint" ]; then
    printf '\n'
    err "$C_YELLOW" "  Suggestion: $hint"
  fi

  if [ -n "$LAST_ERR_LINES" ]; then
    printf '\n'
    err "$C_GRAY" "  Last output from the failed command:"
    printf '%s\n' "$LAST_ERR_LINES" | tail -n 6 | while IFS= read -r line; do
      err "$C_GRAY" "    $line"
    done
  fi

  if [ -n "$LOG_FILE" ]; then
    printf '\n'
    err "$C_GRAY" "  Full log: $LOG_FILE"
  fi
  log "FAILED: $msg"
  exit 1
}

# ----------------------------------------------------------------------------
# Prompts
# ----------------------------------------------------------------------------

# ask_line PROMPT -> sets ANSWER (reads from the terminal)
ask_line() {
  [ "$INTERACTIVE" = 1 ] || die "This needs an answer, but no terminal is available. Re-run with --yes and the options you need."
  printf '  %s' "$1" >/dev/tty
  ANSWER=""
  IFS= read -r ANSWER </dev/tty || ANSWER=""
}

# confirm QUESTION DEFAULT(y|n) -> returns 0 for yes, 1 for no
confirm() {
  [ "$YES" = 1 ] && return 0
  local def="${2:-y}" suffix
  if [ "$def" = y ]; then suffix="[Y/n]"; else suffix="[y/N]"; fi
  while true; do
    ask_line "$1 $suffix "
    case "$ANSWER" in
      "")        [ "$def" = y ] && return 0 || return 1 ;;
      y|Y|yes|YES|Yes) return 0 ;;
      n|N|no|NO|No)    return 1 ;;
      *) printf '  Please answer y or n.\n' >/dev/tty ;;
    esac
  done
}

# action_menu VERSION -> sets ACTION
action_menu() {
  err "$C_YELLOW" "  Burrow $1 is already installed."
  printf '\n'
  printf '    1) Update to the latest version\n'
  printf '    2) Reinstall\n'
  printf '    3) Repair the application shortcut\n'
  printf '    4) Uninstall\n'
  printf '    5) Cancel\n\n'
  while true; do
    ask_line "Choose an option [1]: "
    case "$ANSWER" in
      ""|1) ACTION="update"; return 0 ;;
      2)    ACTION="reinstall"; return 0 ;;
      3)    ACTION="shortcut"; return 0 ;;
      4)    ACTION="uninstall"; return 0 ;;
      5)    cancel ;;
      *)    printf '  Please enter a number from 1 to 5.\n' >/dev/tty ;;
    esac
  done
}

# ----------------------------------------------------------------------------
# Running commands
# ----------------------------------------------------------------------------

# run_cmd CMD ARGS...  - runs with output captured to the log and a spinner
# in a visible step. Sets LAST_RC, LAST_STDOUT, LAST_STDERR. Never exits.
run_cmd() {
  log "> $*"
  local out err_f
  out="$(mktemp "${TMPDIR:-/tmp}/burrow-out.XXXXXX")" || die "Could not create a temporary file."
  err_f="$(mktemp "${TMPDIR:-/tmp}/burrow-err.XXXXXX")" || die "Could not create a temporary file."
  TMP_FILES="$TMP_FILES $out $err_f"

  "$@" >"$out" 2>"$err_f" </dev/null &
  local pid=$!
  SPIN_PID=$pid

  local i=0
  local frames='|/-\'
  if [ "$SHOW_SPIN" = 1 ]; then printf ' '; fi
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$SHOW_SPIN" = 1 ]; then
      printf '\b%s' "${frames:$((i % 4)):1}"
      i=$((i + 1))
    fi
    sleep 0.12
  done
  wait "$pid"
  LAST_RC=$?
  SPIN_PID=""
  if [ "$SHOW_SPIN" = 1 ]; then printf '\b'; fi

  LAST_STDOUT="$(cat "$out" 2>/dev/null)"
  LAST_STDERR="$(cat "$err_f" 2>/dev/null)"
  if [ -n "$LAST_STDOUT" ] && [ -n "$LOG_FILE" ]; then printf '%s\n' "$LAST_STDOUT" | sed 's/^/    /' >>"$LOG_FILE" 2>/dev/null; fi
  if [ -n "$LAST_STDERR" ] && [ -n "$LOG_FILE" ]; then printf '%s\n' "$LAST_STDERR" | sed 's/^/    [stderr] /' >>"$LOG_FILE" 2>/dev/null; fi
  log "    exit code $LAST_RC"
  rm -f "$out" "$err_f"
  return 0
}

# run_or_die CMD ARGS... - like run_cmd but stops with an error on failure.
run_or_die() {
  run_cmd "$@"
  if [ "$LAST_RC" -ne 0 ]; then
    LAST_ERR_LINES="$(printf '%s\n%s\n' "$LAST_STDERR" "$LAST_STDOUT" | awk 'NF')"
    die "$(basename "$1") failed with exit code $LAST_RC."
  fi
}

# ----------------------------------------------------------------------------
# Environment, validation and checks
# ----------------------------------------------------------------------------

init_environment() {
  case "$OS_NAME" in
    Linux|Darwin) ;;
    *) die "This installer supports Linux and macOS. Use the PowerShell installer on Windows." ;;
  esac

  if [ -z "${HOME:-}" ] || [ ! -d "$HOME" ]; then
    die "The HOME directory could not be found."
  fi

  if [ "$OS_NAME" = "Darwin" ]; then
    DATA_DIR="$HOME/Library/Application Support/Burrow"
    DEFAULT_LOG="$HOME/Library/Logs/Burrow/install.log"
    MENU_SHORTCUT="$HOME/Applications/Burrow.command"
    DESKTOP_DIR="$HOME/Desktop"
    DESKTOP_SHORTCUT_PATH="$DESKTOP_DIR/Burrow.command"
  else
    DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/burrow-installer"
    DEFAULT_LOG="${XDG_STATE_HOME:-$HOME/.local/state}/burrow/install.log"
    MENU_SHORTCUT="${XDG_DATA_HOME:-$HOME/.local/share}/applications/burrow.desktop"
    DESKTOP_DIR=""
    if command -v xdg-user-dir >/dev/null 2>&1; then DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null)"; fi
    [ -n "$DESKTOP_DIR" ] || DESKTOP_DIR="$HOME/Desktop"
    DESKTOP_SHORTCUT_PATH="$DESKTOP_DIR/Burrow.desktop"
  fi
  ICON_PATH="$DATA_DIR/burrow.ico"

  LOG_FILE="${LOG_PATH:-$DEFAULT_LOG}"
  if ! mkdir -p "$(dirname "$LOG_FILE")" 2>/dev/null || ! touch "$LOG_FILE" 2>/dev/null; then
    LOG_FILE="${TMPDIR:-/tmp}/burrow-install.log"
    touch "$LOG_FILE" 2>/dev/null || LOG_FILE=""
  fi
  if [ -n "$LOG_FILE" ] && [ -f "$LOG_FILE" ] && [ "$(wc -c <"$LOG_FILE" 2>/dev/null || echo 0)" -gt 1048576 ]; then
    : >"$LOG_FILE"
  fi

  log "============================================================"
  log "Burrow installer v$INSTALLER_VERSION, bash ${BASH_VERSION:-unknown}, $(uname -srm)"
}

# validate_index VALUE -> prints the normalised URL, returns non-zero if invalid
validate_index() {
  local value="$1"
  local re='^https://[^/@?#[:space:]]+(/[^?#[:space:]]*)?/simple/?$'
  if [[ "$value" =~ $re ]]; then
    printf '%s\n' "${value%/}"
    return 0
  fi
  return 1
}

INVALID_INDEX_MSG="The index must be an HTTPS package index URL ending in /simple, without credentials or query strings."

# resolve_index -> sets INDEX from the BURROW_INDEX_URL constant
resolve_index() {
  case "$BURROW_INDEX_URL" in
    *example.com*) die "The package index has not been configured. Edit BURROW_INDEX_URL at the top of this script." ;;
  esac
  INDEX="$(validate_index "$BURROW_INDEX_URL")" || die "$INVALID_INDEX_MSG"
}

# index_reachable URL -> 0 if the server answers at all (even 401/404)
index_reachable() {
  command -v curl >/dev/null 2>&1 || die "curl is required but was not found. Install curl and run this again."
  local code
  code="$(curl -sS -o /dev/null -I --max-time 20 -w '%{http_code}' "$1" 2>>"${LOG_FILE:-/dev/null}")"
  log "Index check returned HTTP ${code:-none}"
  [ -n "$code" ] && [ "$code" != "000" ]
}

# ----------------------------------------------------------------------------
# uv
# ----------------------------------------------------------------------------

find_uv() {
  local p
  p="$(command -v uv 2>/dev/null)"
  if [ -n "$p" ]; then printf '%s\n' "$p"; return 0; fi
  local candidate
  for candidate in \
    "${UV_INSTALL_DIR:+$UV_INSTALL_DIR/uv}" \
    "$HOME/.local/bin/uv" \
    "$HOME/.cargo/bin/uv"; do
    if [ -n "$candidate" ] && [ -x "$candidate" ]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

uv_installer_url() {
  if [ -n "$UV_INSTALLER_URL" ]; then
    case "$UV_INSTALLER_URL" in
      https://*) printf '%s\n' "$UV_INSTALLER_URL"; return 0 ;;
      *) die "The uv installer URL must use HTTPS." ;;
    esac
  fi
  if [ -n "$UV_VERSION" ]; then
    [[ "$UV_VERSION" =~ ^[0-9][0-9A-Za-z.+-]*$ ]] || die "'$UV_VERSION' is not a valid uv version."
    printf 'https://astral.sh/uv/%s/install.sh\n' "$UV_VERSION"
    return 0
  fi
  printf 'https://astral.sh/uv/install.sh\n'
}

install_uv() {
  command -v curl >/dev/null 2>&1 || die "curl is required to download uv but was not found."
  local url installer
  url="$(uv_installer_url)"
  installer="$(mktemp "${TMPDIR:-/tmp}/uv-install.XXXXXX")" || die "Could not create a temporary file."
  TMP_FILES="$TMP_FILES $installer"

  log "Downloading uv installer from $url"
  if ! curl -fsSL --max-time 120 -o "$installer" "$url" 2>>"${LOG_FILE:-/dev/null}"; then
    die "Could not download the uv installer from $url. Check your network, or use --uv-installer-url with an internal mirror."
  fi

  run_or_die sh "$installer"
  rm -f "$installer"

  # Pick up the PATH change the installer made for new shells.
  PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
  export PATH
}

# ----------------------------------------------------------------------------
# Burrow
# ----------------------------------------------------------------------------

# burrow_version -> prints the installed version, or nothing
burrow_version() {
  [ -n "$UV" ] || return 0
  run_cmd "$UV" tool list
  [ "$LAST_RC" -eq 0 ] || return 0
  printf '%s\n' "$LAST_STDOUT" | awk '$1 == "burrow" { sub(/^v/, "", $2); print $2; exit }'
}

# get_launcher -> sets LAUNCHER
get_launcher() {
  [ -n "$UV" ] || die "uv was not found, so Burrow is not installed."
  run_or_die "$UV" tool dir --bin
  local dir
  dir="$(printf '%s\n' "$LAST_STDOUT" | first_line)"
  [ -n "$dir" ] || die "uv did not report its tools bin directory."
  LAUNCHER="$dir/burrow"
  [ -x "$LAUNCHER" ] || die "Burrow was not found in the uv tools bin directory. Install Burrow first."
}

write_shortcut() {
  local target="$1" launcher="$2" icon="$3"
  mkdir -p "$(dirname "$target")" || die "Could not create $(dirname "$target")."

  if [ "$OS_NAME" = "Darwin" ]; then
    {
      printf '#!/bin/bash\n'
      printf 'exec %q\n' "$launcher"
    } >"$target" || die "Could not write $target."
    chmod +x "$target"
  else
    local exec_path="$launcher"
    exec_path="${exec_path//\\/\\\\}"
    exec_path="${exec_path//\"/\\\"}"
    {
      printf '[Desktop Entry]\n'
      printf 'Type=Application\n'
      printf 'Name=Burrow\n'
      printf 'Comment=Burrow - RabbitMQ terminal workspace\n'
      printf 'Exec="%s"\n' "$exec_path"
      printf 'Terminal=true\n'
      printf 'Categories=Development;Network;\n'
      if [ -n "$icon" ]; then printf 'Icon=%s\n' "$icon"; fi
    } >"$target" || die "Could not write $target."
    chmod +x "$target"
  fi
  log "Created shortcut $target"
}

create_shortcuts() {
  local launcher="$1" icon=""
  mkdir -p "$DATA_DIR" || die "Could not create $DATA_DIR."

  # The icon is optional on Linux and macOS: a missing icon never blocks the shortcut.
  run_cmd "$launcher" --icon-path
  if [ "$LAST_RC" -eq 0 ]; then
    local src
    src="$(printf '%s\n' "$LAST_STDOUT" | last_line)"
    if [ -n "$src" ] && [ -f "$src" ]; then
      cp -f "$src" "$ICON_PATH" 2>/dev/null && icon="$ICON_PATH"
    fi
  fi
  [ -n "$icon" ] || log "No icon available; creating shortcut without one."

  write_shortcut "$MENU_SHORTCUT" "$launcher" "$icon"
  if [ "$DESKTOP_SHORTCUT" = 1 ]; then
    write_shortcut "$DESKTOP_SHORTCUT_PATH" "$launcher" "$icon"
  fi
  if [ "$OS_NAME" != "Darwin" ] && command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$(dirname "$MENU_SHORTCUT")" >/dev/null 2>&1 || true
  fi
}

remove_burrow_files() {
  local path
  for path in "$MENU_SHORTCUT" "$DESKTOP_SHORTCUT_PATH" "$ICON_PATH"; do
    if [ -n "$path" ] && [ -f "$path" ]; then
      rm -f "$path" && log "Removed $path"
    fi
  done
  rmdir "$DATA_DIR" 2>/dev/null || true
}

# ----------------------------------------------------------------------------
# Main flow
# ----------------------------------------------------------------------------

main() {
  init_environment
  banner

  if [ "$(id -u 2>/dev/null)" = "0" ]; then
    ui "$C_YELLOW" "  Note: root is not needed. Burrow installs per user, and running as root installs it for root only."
    blank
  fi

  UV="$(find_uv)"
  local installed_version=""
  if [ -n "$UV" ]; then installed_version="$(burrow_version)"; fi
  log "uv: ${UV:-none}; Burrow: ${installed_version:-none}"

  # Decide what to do.
  ACTION="install"
  [ "$SHORTCUT_ONLY" = 1 ] && ACTION="shortcut"
  [ "$UNINSTALL" = 1 ] && ACTION="uninstall"
  if [ "$ACTION" = "install" ] && [ -n "$installed_version" ]; then
    if [ "$YES" = 1 ] || [ "$INTERACTIVE" = 0 ]; then
      ACTION="update"
    else
      action_menu "$installed_version"
      printf '\n'
    fi
  fi
  log "Action: $ACTION"

  local install_like=0
  case "$ACTION" in install|update|reinstall) install_like=1 ;; esac

  # uv: offer to install it if needed.
  local need_uv=0 uv_url=""
  if [ "$install_like" = 1 ] && [ -z "$UV" ]; then
    need_uv=1
    uv_url="$(uv_installer_url)"
    if [ "$INSTALL_UV" = 0 ]; then
      ui "" "  Burrow is installed with uv, which was not found on this machine."
      ui "$C_GRAY" "  It can be installed for you from $uv_url"
      blank
      if ! confirm "Install uv now?" y; then
        err "$C_YELLOW" "  uv is required. Install it from https://docs.astral.sh/uv/getting-started/installation/"
        err "$C_YELLOW" "  and run this installer again."
        cancel
      fi
    fi
  fi

  # Package index.
  INDEX=""
  if [ "$install_like" = 1 ]; then resolve_index; fi

  # Build the plan. Each item is one visible step.
  PLAN=()
  case "$ACTION" in
    install|update|reinstall)
      local verb
      case "$ACTION" in install) verb="Install" ;; update) verb="Update" ;; reinstall) verb="Reinstall" ;; esac
      PLAN+=("Check that the package index is reachable")
      [ "$need_uv" = 1 ] && PLAN+=("Install uv from $uv_url")
      PLAN+=("$verb Burrow from $INDEX")
      PLAN+=("Save the update index for Burrow")
      if [ "$NO_SHORTCUT" = 0 ]; then
        if [ "$DESKTOP_SHORTCUT" = 1 ]; then PLAN+=("Create application-menu and Desktop shortcuts")
        else PLAN+=("Create an application-menu shortcut"); fi
      fi
      ;;
    shortcut)
      PLAN+=("Locate the installed Burrow")
      PLAN+=("Create shortcuts")
      ;;
    uninstall)
      PLAN+=("Remove Burrow (via uv)")
      PLAN+=("Remove shortcuts")
      ;;
  esac
  STEP_TOTAL=${#PLAN[@]}

  ui "$C_WHITE" "  This will:"
  local item
  for item in "${PLAN[@]}"; do ui "" "    - $item"; done
  ui "$C_GRAY" "  Log file: $LOG_FILE"
  blank
  confirm "Continue?" y || cancel
  blank

  export PYTHONIOENCODING=utf-8
  LAUNCHER=""

  case "$ACTION" in
    install|update|reinstall)
      step "Checking the package index"
      index_reachable "$INDEX" || die "Could not reach $INDEX. Are you on the VPN or corporate network?"
      step_done "reachable"

      if [ "$need_uv" = 1 ]; then
        step "Installing uv"
        install_uv
        UV="$(find_uv)"
        [ -n "$UV" ] || die "uv was installed but could not be located. Open a new terminal and run this again."
        step_done
      fi

      local step_text uv_args
      case "$ACTION" in
        install)   step_text="Installing Burrow";   uv_args=(tool install) ;;
        update)    step_text="Updating Burrow";     uv_args=(tool install --upgrade) ;;
        reinstall) step_text="Reinstalling Burrow"; uv_args=(tool install --reinstall) ;;
      esac
      step "$step_text"
      run_or_die "$UV" "${uv_args[@]}" --default-index "burrow=$INDEX" --system-certs burrow
      step_done

      step "Saving the update index"
      get_launcher
      run_or_die "$LAUNCHER" --set-update-index "$INDEX"
      step_done

      if [ "$NO_SHORTCUT" = 0 ]; then
        step "Creating shortcuts"
        create_shortcuts "$LAUNCHER"
        step_done
      fi
      ;;

    shortcut)
      step "Locating Burrow"
      get_launcher
      step_done "found"
      step "Creating shortcuts"
      create_shortcuts "$LAUNCHER"
      step_done
      ;;

    uninstall)
      step "Removing Burrow"
      if [ -n "$installed_version" ]; then
        run_or_die "$UV" tool uninstall burrow
        step_done
      else
        step_done "not installed"
      fi
      step "Removing shortcuts"
      remove_burrow_files
      step_done
      ;;
  esac

  # Finish.
  blank
  if [ "$ACTION" = "uninstall" ]; then
    ui "$C_GREEN" "  Burrow was uninstalled. Your settings and captures are still available."
    ui "$C_GRAY" "  uv was left in place. Log: $LOG_FILE"
    return 0
  fi

  local final_version version_text=""
  final_version="$(burrow_version)"
  [ -n "$final_version" ] && version_text=" $final_version"
  case "$ACTION" in
    update)    ui "$C_GREEN" "  Burrow$version_text is up to date." ;;
    reinstall) ui "$C_GREEN" "  Burrow$version_text was reinstalled." ;;
    shortcut)  ui "$C_GREEN" "  The Burrow shortcut was repaired." ;;
    *)         ui "$C_GREEN" "  Burrow$version_text is installed." ;;
  esac

  if ! command -v burrow >/dev/null 2>&1 && [ -n "$LAUNCHER" ] && { [ "$YES" = 1 ] || [ "$INTERACTIVE" = 1 ]; }; then
    blank
    if confirm "Add the burrow command to your PATH?" y; then
      run_cmd "$UV" tool update-shell
      if [ "$LAST_RC" -eq 0 ]; then
        ui "$C_GRAY" "  Done. Open a new terminal to use the burrow command."
      else
        ui "$C_YELLOW" "  Could not update PATH automatically. Run: uv tool update-shell"
      fi
    fi
  fi

  blank
  if [ "$NO_SHORTCUT" = 0 ]; then
    if [ "$OS_NAME" = "Darwin" ]; then
      ui "" "  Open Burrow from ~/Applications (or Spotlight), or run: $LAUNCHER"
    else
      ui "" "  Open Burrow from your application menu, or run: $LAUNCHER"
    fi
  fi
  ui "$C_GRAY" "  To update later, re-run this installer or run: uv tool upgrade burrow"
  ui "$C_GRAY" "  Log: $LOG_FILE"

  if [ -n "$LAUNCHER" ]; then
    local launch_now=$LAUNCH
    if [ "$launch_now" = 0 ] && [ "$INTERACTIVE" = 1 ] && [ "$YES" = 0 ]; then
      blank
      confirm "Launch Burrow now?" y && launch_now=1
    fi
    if [ "$launch_now" = 1 ]; then
      log "Launching $LAUNCHER"
      exec "$LAUNCHER"
    fi
  fi
}

main
exit 0
