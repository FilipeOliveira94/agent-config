"""Run in the designated main checkout. The server derives identity from the socket."""
import argparse
import json
import socket

UNKNOWN = "Unconfirmed. Check the PR before retrying."


def send(request):
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(130)
            sock.connect("/run/batch-merge.sock")
            sock.sendall(json.dumps(request).encode() + b"\n")
            result = sock.makefile("rb").readline(1024)
    except OSError:
        raise SystemExit(UNKNOWN) from None
    if result != b"merged\n":
        if result.endswith(b"\n") and result.startswith((b"blocked:", b"unconfirmed:")):
            raise SystemExit(result.decode(errors="replace").strip())
        raise SystemExit(UNKNOWN)
    print("merged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("repo")
    parser.add_argument("number", type=int)
    parser.add_argument("head")
    send(vars(parser.parse_args()))
