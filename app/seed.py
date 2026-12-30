import os
from getpass import getpass
from .core import create_user
email = os.getenv("ADMIN_EMAIL") or input("Admin email: ")
name = os.getenv("ADMIN_NAME") or input("Name: ")
pw = os.getenv("ADMIN_PASSWORD") or getpass("Password (8+ chars): ")
if len(pw) < 8:
    raise SystemExit("Password too short")
create_user(email, name, pw, "admin")
print("Admin created")
