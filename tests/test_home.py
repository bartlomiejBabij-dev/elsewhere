from elsewhere.home import inventory

from .support import ProjectTest


class InventoryTest(ProjectTest):
    def test_tells_tools_from_personal_files(self):
        self.write(
            {
                ".bashrc": "",
                ".netrc": "",
                ".nvm/nvm.sh": "",
                ".cargo/bin/cargo": "",
                ".cargo/credentials.toml": "",
                ".config/gh/hosts.yml": "",
                ".local/bin/tool": "",
                ".local/share/uv/python": "",
                ".local/share/notes/todo.txt": "",
                "Documents/letter.txt": "",
            },
            root=self.home,
        )
        tools, personal = inventory(self.home)
        self.assertEqual(tools, [".cargo/bin", ".local/bin", ".local/share/uv", ".nvm"])
        self.assertEqual(
            personal,
            [
                ".bashrc",
                ".cargo/credentials.toml",
                ".config/gh",
                ".local/share/notes",
                ".netrc",
                "Documents",
            ],
        )

    def test_an_empty_home(self):
        self.assertEqual(inventory(self.home), ([], []))
