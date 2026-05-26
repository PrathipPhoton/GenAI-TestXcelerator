import os
import socket
import getpass
import platform
class MachineInfo():
    def machine_name(self,prefer_fqdn: bool = False) -> str:
        """Return short hostname or FQDN if prefer_fqdn=True."""
        self.name = socket.getfqdn() if prefer_fqdn else socket.gethostname()
        if self.name in ("", None, "localhost", "localhost.localdomain"):
            self.name = platform.node() or os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or name
        return self.name

    def current_user(self,include_domain: bool = False) -> str | None:
        """Return username; on Windows optionally DOMAIN\\user."""
        self.user = None
        try:
             self.user = getpass.getuser()
        except Exception:
             self.user = os.environ.get("USERNAME") or os.environ.get("USER")
        return  self.user

