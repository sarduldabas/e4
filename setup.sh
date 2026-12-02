#!/usr/bin/env bash
# One script that checks everything this app needs and installs what is missing. Safe to run again at any time: what is there is left alone.
#   macOS : Xcode command line tools, Python 3.12+, Node 20+ (Homebrew only if they are missing and you are an administrator; otherwise they go into ~/.local), git, curl, the Python packages of agents/ and backend/, the npm packages of the
#           front end, agents/.env. Then it tests that all of it really works.
#   Linux : the same checks for Python, Node and the packages (the system packages themselves you install with your package manager).
# Called by run.command and by ./start-all.sh --install; you can also run it by hand:  bash setup.sh
#   bash setup.sh --with-office   also installs LibreOffice (only needed to read old .doc/.xls/.ppt files; about 1 GB)
# Works on a freshly downloaded folder too (no need to make the files executable first: run it with `bash`).
set -u
root="$(cd "$(dirname "$0")" && pwd)"
WITH_OFFICE=1  # LibreOffice draws the slides for the vision check: installed by default (--no-office skips it)
for a in "$@"; do [ "$a" = "--no-office" ] && WITH_OFFICE=0; done
OS="$(uname -s)"
ARCH="$(uname -m)"
MIN_PY="3.12"
MIN_NODE=20
PROBLEMS=()
export PATH="$HOME/.local/bin:$PATH"   # where the no-admin installs of Python (uv) and Node end up

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
ok()   { printf '  \033[32mOK\033[0m   %s\n' "$*"; }
info() { printf '       %s\n' "$*"; }
warn() { printf '  \033[33m!!\033[0m   %s\n' "$*"; }
die()  { printf '\n\033[31mStopped:\033[0m %s\n' "$*"; [ -n "${2:-}" ] && printf '%s\n' "$2"; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

# ------------------------------------------------------------------------------------------------ helpers
load_brew() {   # makes `brew` and everything it installed available in this shell (Apple Silicon and Intel locations)
  for b in /opt/homebrew/bin/brew /usr/local/bin/brew /home/linuxbrew/.linuxbrew/bin/brew; do
    [ -x "$b" ] && { eval "$("$b" shellenv)"; return 0; }
  done
  have brew
}

persist_brew() {   # new Terminal windows must find brew too: add it to ~/.zprofile once
  local b line
  for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do
    [ -x "$b" ] || continue
    line="eval \"\$($b shellenv)\""
    grep -qsF "$line" "$HOME/.zprofile" 2>/dev/null || { echo "$line" >> "$HOME/.zprofile"; info "added Homebrew to ~/.zprofile (new Terminal windows find it)"; }
    return 0
  done
}

py_ok() { "$1" -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" 2>/dev/null; }

find_python() {
  local p
  for p in ${PYTHON:-} python3.13 python3.12 python3 python \
           /opt/homebrew/opt/python@3.12/bin/python3.12 /usr/local/opt/python@3.12/bin/python3.12 \
           /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 /Library/Frameworks/Python.framework/Versions/3.13/bin/python3; do
    { command -v "$p" >/dev/null 2>&1 || [ -x "$p" ]; } || continue
    py_ok "$p" && { command -v "$p" 2>/dev/null || echo "$p"; return 0; }
  done
  return 1
}

node_major() { have node && node -v 2>/dev/null | sed 's/^v//; s/\..*//'; }

retry() {   # retry <times> <command...>: networks at work are flaky
  local n="$1"; shift
  local i
  for i in $(seq 1 "$n"); do
    "$@" && return 0
    [ "$i" -lt "$n" ] && { warn "did not work, trying again ($i of $n) ..."; sleep 3; }
  done
  return 1
}

is_admin() { [ "$OS" != Darwin ] || id -Gn 2>/dev/null | tr ' ' '\n' | grep -qx admin; }

persist_local_bin() {   # new Terminal windows must find what was installed into ~/.local/bin
  local line='export PATH="$HOME/.local/bin:$PATH"'
  grep -qsF "$line" "$HOME/.zprofile" 2>/dev/null || { echo "$line" >> "$HOME/.zprofile"; info "added ~/.local/bin to ~/.zprofile (new Terminal windows find it)"; }
}

# Python without admin rights and without Homebrew: uv (a small single program) downloads a ready-made Python into the user's own folder.
install_python_user() {
  info "Installing Python $MIN_PY into your own folder (no admin rights needed) ..."
  have uv || retry 3 sh -c 'curl -LsSf https://astral.sh/uv/install.sh | sh' || return 1
  export PATH="$HOME/.local/bin:$PATH"; hash -r
  retry 2 uv python install 3.12 || return 1
  persist_local_bin
}

# Node without admin rights and without Homebrew: the official tar.gz from nodejs.org, unpacked into ~/.local/node.
install_node_user() {
  local os arch sums file dir
  case "$OS" in Darwin) os=darwin;; *) os=linux;; esac
  case "$ARCH" in arm64|aarch64) arch=arm64;; *) arch=x64;; esac
  info "Installing Node $MIN_NODE into your own folder (no admin rights needed) ..."
  sums="$(retry 3 curl -fsSL "https://nodejs.org/dist/latest-v${MIN_NODE}.x/SHASUMS256.txt")" || return 1
  file="$(printf '%s\n' "$sums" | awk '{print $2}' | grep -E "^node-v[0-9.]+-${os}-${arch}\.tar\.gz$" | head -1)"
  [ -n "$file" ] || return 1
  dir="$HOME/.local/node"; mkdir -p "$dir" "$HOME/.local/bin"
  retry 3 curl -fsSL -o "$dir/$file" "https://nodejs.org/dist/latest-v${MIN_NODE}.x/$file" || return 1
  rm -rf "$dir/current" && mkdir -p "$dir/current" && tar xzf "$dir/$file" -C "$dir/current" --strip-components=1 || return 1
  rm -f "$dir/$file"
  for b in node npm npx; do ln -sf "$dir/current/bin/$b" "$HOME/.local/bin/$b"; done
  hash -r; persist_local_bin
}

manual_help() {
  cat <<TXT

  If the download is blocked (VPN, proxy, firewall), install by hand and run ./setup.sh again:
    Python 3.12+ :  https://www.python.org/downloads/macos/   (the macOS installer .pkg)
    Node.js 20+  :  https://nodejs.org/en/download            (the macOS installer .pkg, LTS)
  Switch the VPN off or on, or ask IT for the proxy address; for pip and npm behind a proxy:
    export HTTPS_PROXY=http://proxy.example:8080
  Certificate errors ("SSL: CERTIFICATE_VERIFY_FAILED"): your company's root certificate is missing; IT knows it.
TXT
}

# A folder downloaded as a zip is marked "from the internet" by macOS (Gatekeeper) and loses the executable bit of the scripts.
if [ "$(uname -s)" = Darwin ]; then xattr -dr com.apple.quarantine "$root" 2>/dev/null || true; fi
chmod +x "$root"/*.sh "$root"/*.command 2>/dev/null || true

# ------------------------------------------------------------------------------------------------ 1. system
say "1/6  Your computer"
case "$OS" in
  Darwin) ok "macOS $(sw_vers -productVersion 2>/dev/null) ($ARCH)";;
  Linux)  ok "Linux ($ARCH): the system packages are yours to install; this script checks and installs the rest";;
  *)      die "Unsupported system: $OS. On Windows use run.bat.";;
esac
have curl || die "curl is missing (it ships with macOS; on Linux install it with your package manager)."
ok "curl"

# ------------------------------------------------------------------------------------------------ 2. Xcode command line tools (macOS)
if [ "$OS" = Darwin ]; then
  say "2/6  Developer tools from Apple (needed for git and for building packages)"
  if xcode-select -p >/dev/null 2>&1 && have git; then
    ok "command line tools installed ($(git --version))"
  else
    info "Not installed yet. A window from Apple will appear: click 'Install' and wait (about 5 to 15 minutes)."
    xcode-select --install >/dev/null 2>&1 || true
    waited=0
    until xcode-select -p >/dev/null 2>&1 && have git; do
      sleep 10; waited=$((waited + 10)); printf '.'
      [ "$waited" -ge 2400 ] && die "The command line tools were not installed within 40 minutes." "  Install them by hand with:  xcode-select --install   and run ./setup.sh again."
    done
    echo; ok "command line tools installed"
  fi

  # ---------------------------------------------------------------------------------------------- 3. Homebrew (only when needed)
  say "3/6  Homebrew (only needed to install Python or Node)"
  load_brew || true
  PY0="$(find_python || true)"; NM0="$(node_major || true)"
  if [ -n "$PY0" ] && [ -n "$NM0" ] && [ "$NM0" -ge "$MIN_NODE" ] && have npm; then
    ok "not needed: Python and Node are already installed"
    have brew && persist_brew
  elif have brew; then
    ok "Homebrew $(brew --version 2>/dev/null | head -1 | sed 's/Homebrew //')"
    persist_brew
  elif is_admin; then
    info "Not installed yet. It will ask for your Mac password once (you do not see the letters while typing)."
    inst="$(mktemp -t brewinstall)"
    if retry 3 curl -fsSL -o "$inst" https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh && /bin/bash "$inst"; then
      rm -f "$inst"
      load_brew && ok "Homebrew installed" && persist_brew || warn "Homebrew was installed but cannot be found in this window; trying without it."
    else
      warn "Homebrew could not be installed; trying without it."
    fi
  else
    ok "this Mac account is not an administrator: Homebrew is skipped, Python and Node go into your own folder instead"
  fi
else
  say "2/6  Developer tools"; ok "not needed on Linux"
  say "3/6  Homebrew"; ok "not needed on Linux"
fi

# ------------------------------------------------------------------------------------------------ 4. Python and Node
say "4/6  Python $MIN_PY or newer, and Node $MIN_NODE or newer"
PY="$(find_python || true)"
if [ -z "$PY" ] && have brew; then
  info "Python $MIN_PY is not there: installing it with Homebrew (a few minutes)."
  retry 2 brew install python@3.12 || warn "brew could not install Python"
  PY="$(find_python || true)"
fi
if [ -z "$PY" ]; then
  install_python_user || warn "the no-admin install of Python did not work"
  hash -r; PY="$(find_python || true)"
fi
if [ -n "$PY" ]; then ok "Python $("$PY" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))') at $PY"
else warn "Python $MIN_PY or newer is missing."; PROBLEMS+=("Python $MIN_PY+"); [ "$OS" = Darwin ] && manual_help; fi

NM="$(node_major || true)"
if { [ -z "$NM" ] || [ "$NM" -lt "$MIN_NODE" ]; } && have brew; then
  info "Node $MIN_NODE or newer is not there${NM:+ (found Node $NM)}: installing it with Homebrew (a few minutes)."
  retry 2 brew install node || warn "brew could not install Node"
  have brew && brew link --overwrite node >/dev/null 2>&1 || true
  hash -r; NM="$(node_major || true)"
fi
if [ -z "$NM" ] || [ "$NM" -lt "$MIN_NODE" ] || ! have npm; then
  install_node_user || warn "the no-admin install of Node did not work"
  hash -r; NM="$(node_major || true)"
fi
if [ -n "$NM" ] && [ "$NM" -ge "$MIN_NODE" ] && have npm; then ok "Node $(node -v), npm $(npm -v)"
else warn "Node $MIN_NODE or newer (with npm) is missing."; PROBLEMS+=("Node $MIN_NODE+"); [ "$OS" = Darwin ] && manual_help; fi

if [ "${#PROBLEMS[@]}" -gt 0 ]; then
  die "Still missing: ${PROBLEMS[*]}." "  Fix that (see above) and run ./setup.sh again. Everything that is already installed is kept."
fi

# ------------------------------------------------------------------------------------------------ 5. the app's own packages
say "5/6  The app's packages (the first time takes a few minutes)"
for name in agents backend; do
  dir="$root/$name"
  [ -f "$dir/requirements.txt" ] || die "$dir/requirements.txt not found. Run this script from the folder of the project."
  if [ -x "$dir/.venv/bin/python" ] && ! py_ok "$dir/.venv/bin/python"; then
    warn "$name/.venv was made with an older Python: making it again"; rm -rf "$dir/.venv"
  fi
  [ -x "$dir/.venv/bin/python" ] || "$PY" -m venv "$dir/.venv" || die "Could not create $name/.venv"
  retry 3 "$dir/.venv/bin/python" -m pip install -q --disable-pip-version-check --upgrade pip || true
  # Company networks re-sign https traffic with their own certificate: the second try lets pip use the Mac's own certificate store (Keychain), where IT has put it.
  retry 2 "$dir/.venv/bin/python" -m pip install -q --disable-pip-version-check -r "$dir/requirements.txt" \
    || retry 2 "$dir/.venv/bin/python" -m pip install -q --disable-pip-version-check --use-feature=truststore -r "$dir/requirements.txt" \
    || die "The Python packages of $name could not be installed." "$(manual_help)"
  ok "$name: Python packages"
done
fe="$root/committee-report-assistant"
[ -f "$fe/package.json" ] || die "$fe/package.json not found."
(cd "$fe" && { retry 2 npm install --no-audit --no-fund --loglevel=error \
    || NODE_OPTIONS="--use-system-ca ${NODE_OPTIONS:-}" retry 2 npm install --no-audit --no-fund --loglevel=error; }) \
  || die "The npm packages of the front end could not be installed." "$(manual_help)"
ok "front end: npm packages"

if [ ! -f "$root/agents/.env" ] && [ -f "$root/agents/.env.example" ]; then
  cp "$root/agents/.env.example" "$root/agents/.env"
  ok "agents/.env created from agents/.env.example (empty: fill it in, or paste your own agents/.env over it)"
else
  ok "agents/.env exists (kept as it is)"
fi
[ -f "$root/agents/.azure-auth-record.json" ] && ok "agents/.azure-auth-record.json is there (the Azure sign-in is remembered)" \
  || info "no agents/.azure-auth-record.json yet: if you have one, put it in the agents folder; otherwise the first model call opens a browser tab to sign in to Azure (once)"

if [ "$WITH_OFFICE" = 1 ]; then
  if have soffice || have libreoffice; then ok "LibreOffice is installed"
  elif have brew; then
    info "Installing LibreOffice (large download, a few minutes) ..."
    retry 2 brew install --cask libreoffice && ok "LibreOffice installed" || warn "LibreOffice could not be installed; old .doc/.xls/.ppt files then have to be saved as .docx/.xlsx/.pptx before upload"
  fi
fi

# ------------------------------------------------------------------------------------------------ 6. does it really work?
say "6/6  Checking that everything works"
fail=0
(cd "$root/agents" && .venv/bin/python -c "import app.main" 2>/tmp/setup-agents.err) && ok "agents: the service loads" || { warn "agents: the service does not load ($(tail -1 /tmp/setup-agents.err 2>/dev/null))"; fail=1; }
(cd "$root/backend" && .venv/bin/python -c "import app.main" 2>/tmp/setup-backend.err) && ok "backend: the service loads" || { warn "backend: the service does not load ($(tail -1 /tmp/setup-backend.err 2>/dev/null))"; fail=1; }
[ -x "$fe/node_modules/.bin/vite" ] && ok "front end: vite is there" || { warn "front end: vite is missing"; fail=1; }
# What the agents will use: read from agents/.env by the service's own settings code. Nothing secret is printed.
(cd "$root/agents" && .venv/bin/python - <<'PYEOF'
from app.config import load_settings
s = load_settings(); l = s.llm
r = l.routing()
print("       model access : " + ("complete" if l.configured else "NOT complete yet (the built-in rules answer until it is)"))
print("       endpoint     : " + (l.endpoint or "empty"))
print("       sign-in      : " + ("Azure account (Entra ID)" if l.use_entra_id and not l.api_key else ("API key" if l.api_key else "not set")))
print("       default model: " + (r["default"] or "empty"))
print("       small/standard/strong/vision: " + " / ".join(r["tiers"][t] or "default" for t in ("small", "standard", "strong", "vision")))
PYEOF
) 2>/dev/null || true
for p in 5173 8001 8002; do
  if lsof -ti "tcp:$p" -sTCP:LISTEN >/dev/null 2>&1; then info "port $p is in use (an earlier start): ./start-all.sh frees it"; fi
done
[ "$fail" = 0 ] || die "Something installed but does not load. Delete the folders agents/.venv, backend/.venv and committee-report-assistant/node_modules and run ./setup.sh again."

printf '\n\033[32mEverything is in place.\033[0m Start the app with:  bash run.command   (or: bash start-all.sh)\n'
printf 'Model settings live in agents/.env (copy of agents/.env.example). After editing it, restart the app. Test them with:  bash check-model.sh\n'
exit 0
