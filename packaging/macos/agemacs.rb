cask "agemacs" do
  version "1.0.0"
  sha256 :no_check

  url "https://github.com/agyapps/agemacs/releases/download/v#{version}/AgyEditor-#{version}-macOS.dmg"
  name "AgyEditor (agemacs)"
  desc "Scientific LaTeX, Typst, Markdown & Quantum Chemistry Companion Editor"
  homepage "https://github.com/agyapps/agemacs"

  depends_on macos: ">= :monterey"

  app "AgyEditor.app"
  binary "#{appdir}/AgyEditor.app/Contents/MacOS/agemacs"

  zap trash: [
    "~/.config/agemacs",
    "~/.agemacs_error.log",
    "~/Library/Preferences/org.agyapps.AgyEditor.plist",
  ]
end
