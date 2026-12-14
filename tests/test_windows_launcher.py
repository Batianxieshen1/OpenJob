from pathlib import Path
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = REPO_ROOT / "scripts" / "windows" / "start_openjob.ps1"
INSTALLER = REPO_ROOT / "scripts" / "windows" / "install_desktop_shortcut.ps1"


class WindowsLauncherTests(unittest.TestCase):
	def test_launcher_is_portable_and_opens_both_services(self):
		text = LAUNCHER.read_text(encoding="utf-8")
		self.assertIn("$PSScriptRoot", text)
		self.assertIn("openjob.main", text)
		self.assertIn("$PythonPath", text)
		self.assertIn("Get-Command", text)
		self.assertIn("$DebugPort = 9222", text)
		self.assertIn("--remote-debugging-port=$DebugPort", text)
		self.assertIn("http://127.0.0.1:8686", text)
		self.assertIn("-WindowStyle Hidden", text)
		self.assertNotIn("C:\\Users\\123", text)

	def test_launcher_supports_chrome_and_edge_selection(self):
		text = LAUNCHER.read_text(encoding="utf-8")
		self.assertIn('[ValidateSet("Auto", "Chrome", "Edge")]', text)
		self.assertIn("Microsoft\\Edge\\Application\\msedge.exe", text)
		self.assertIn("Google\\Chrome\\Application\\chrome.exe", text)
		self.assertIn("Find-BrowserExecutable", text)
		self.assertIn("OpenJobEdge", text)
		self.assertIn("msEdgeStartupBoost", text)

	def test_installer_creates_a_shortcut_to_the_launcher(self):
		text = INSTALLER.read_text(encoding="utf-8")
		self.assertIn("CreateShortcut", text)
		self.assertIn("start_openjob.ps1", text)
		self.assertIn('GetFolderPath("Desktop")', text)
		self.assertIn("-WindowStyle Hidden", text)
		self.assertIn("-Browser $Browser", text)
		self.assertNotIn("C:\\Users\\123", text)


if __name__ == "__main__":
	unittest.main()
