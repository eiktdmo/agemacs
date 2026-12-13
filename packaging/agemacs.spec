Name:           agemacs
Version:        1.0.0
Release:        1%{?dist}
Summary:        Scientific LaTeX, Typst, Markdown & Quantum Chemistry Companion Editor

License:        MIT
URL:            https://github.com/agyapps/agemacs
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

Requires:       python3 >= 3.10
Requires:       python3-pyqt6
Recommends:     poppler-utils
Recommends:     aspell
Suggests:       typst
Suggests:       ripgrep

%description
AgyEditor (agemacs) is a lightweight PyQt6 scientific text editor featuring
Emacs, Vim, and Standard keybinding modes, live LaTeX and Typst PDF preview,
JSON-RPC LSP diagnostics, project-wide search and replace, named workspaces,
Git gutter indicators, real-time collaboration, and AgyMolden integration.

%prep
%setup -q

%build
# Pure Python application; no native compilation required.

%install
rm -rf %{buildroot}
install -d %{buildroot}%{_libdir}/agemacs/relay
install -d %{buildroot}%{_libdir}/agemacs/assets
install -d %{buildroot}%{_bindir}
install -d %{buildroot}%{_datadir}/applications
install -d %{buildroot}%{_datadir}/metainfo
install -d %{buildroot}%{_datadir}/icons/hicolor/256x256/apps

for f in *.py; do
    case "$f" in
        test_*.py) continue ;;
    esac
    install -m 0644 "$f" %{buildroot}%{_libdir}/agemacs/"$f"
done
install -m 0644 words_*.txt.gz requirements.txt pyproject.toml README.md %{buildroot}%{_libdir}/agemacs/
install -m 0644 relay/worker.js relay/wrangler.toml relay/ws_relay.py %{buildroot}%{_libdir}/agemacs/relay/
install -m 0644 assets/icon-256.png %{buildroot}%{_libdir}/agemacs/assets/icon-256.png

cat > %{buildroot}%{_bindir}/agemacs <<'EOF'
#!/usr/bin/env bash
exec python3 %{_libdir}/agemacs/editor.py "$@"
EOF
chmod 0755 %{buildroot}%{_bindir}/agemacs

install -m 0644 assets/icon-256.png %{buildroot}%{_datadir}/icons/hicolor/256x256/apps/org.agyapps.AgyEditor.png
install -m 0644 assets/icon-256.png %{buildroot}%{_datadir}/icons/hicolor/256x256/apps/agemacs.png
install -m 0644 packaging/desktop/org.agyapps.AgyEditor.desktop %{buildroot}%{_datadir}/applications/org.agyapps.AgyEditor.desktop
install -m 0644 packaging/desktop/org.agyapps.AgyEditor.metainfo.xml %{buildroot}%{_datadir}/metainfo/org.agyapps.AgyEditor.metainfo.xml

%files
%license README.md
%{_bindir}/agemacs
%{_libdir}/agemacs/
%{_datadir}/applications/org.agyapps.AgyEditor.desktop
%{_datadir}/metainfo/org.agyapps.AgyEditor.metainfo.xml
%{_datadir}/icons/hicolor/256x256/apps/org.agyapps.AgyEditor.png
%{_datadir}/icons/hicolor/256x256/apps/agemacs.png

%changelog
* Sat Dec 12 2026 AgyApps Maintainers <maintainers@agyapps.org> - 1.0.0-1
- Initial 1.0.0 RPM package release
