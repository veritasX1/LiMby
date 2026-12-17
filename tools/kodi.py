#!/usr/bin/env python3
"""Talks to Kodi on the stick over JSON-RPC (TCP 9090).

  kodi.py ReloadSkin                 run a builtin (through script.limby.helfer)
  kodi.py rpc Method '{"a": 1}'      call a JSON-RPC method, print the result
  kodi.py taste up|down|left|right|select|back|info|menu   press a key
  kodi.py labels System.CurrentWindow Container.Content     read info labels
"""
import json
import socket
import sys

HOST = "127.0.0.1"  # adb forward tcp:9090 tcp:9090 (Kodi only listens on the stick itself)


def rpc(method, params=None):
    """One request; skips Kodi's own notifications that arrive on the same socket."""
    dec = json.JSONDecoder()
    with socket.create_connection((HOST, 9090), 15) as s:
        s.sendall(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode())
        puffer = ""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                raise ConnectionError("Kodi hat die Verbindung geschlossen")
            puffer += chunk.decode("utf-8", "replace")
            while puffer.strip():
                try:
                    obj, ende = dec.raw_decode(puffer.lstrip())
                except ValueError:
                    break
                puffer = puffer.lstrip()[ende:]
                if obj.get("id") == 1:
                    return obj


TASTEN = {"up": "Input.Up", "down": "Input.Down", "left": "Input.Left", "right": "Input.Right",
          "select": "Input.Select", "back": "Input.Back", "info": "Input.Info", "menu": "Input.ContextMenu",
          "home": "Input.Home"}

if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    if args[0] == "rpc":
        print(json.dumps(rpc(args[1], json.loads(args[2]) if len(args) > 2 else None), ensure_ascii=False, indent=1))
    elif args[0] == "taste":
        for t in args[1:]:
            rpc(TASTEN[t])
    elif args[0] == "labels":
        print(json.dumps(rpc("XBMC.GetInfoLabels", {"labels": args[1:]}).get("result"), ensure_ascii=False, indent=1))
    else:
        # builtins have no JSON-RPC method of their own; the LiMby helper runs them
        befehl = args[0] if "(" in args[0] else args[0] + "()"
        print(json.dumps(rpc("Addons.ExecuteAddon", {"addonid": "script.limby.helfer", "params": ["builtin", befehl]}), ensure_ascii=False))
