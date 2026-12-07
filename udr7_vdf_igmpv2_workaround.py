#!/usr/bin/env python3
"""Send one IGMPv2 General Query on a dedicated IPTV LAN bridge."""

import argparse
from dataclasses import dataclass
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys

sys.dont_write_bytecode = True
from verify_igmpv2_package import verify_scripts


ALL_HOSTS = "224.0.0.1"
ROUTER_ALERT = b"\x94\x04\x00\x00"
MAX_RESPONSE_SECONDS = 10


@dataclass(frozen=True)
class Settings:
    interface: str
    source_ipv4: IPv4Address
    interval_seconds: int


def load_settings(path):
    values = json.loads(path.read_text(encoding="utf-8-sig"))
    keys = {"interface", "source_ipv4", "interval_seconds"}
    if not isinstance(values, dict) or values.keys() != keys:
        raise ValueError("configuration must contain exactly interface, source_ipv4 and interval_seconds")
    lan = values["interface"]
    if not isinstance(lan, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}", lan):
        raise ValueError("interface must be a valid Linux bridge name, such as br40")
    address = values["source_ipv4"]
    if not isinstance(address, str):
        raise ValueError("source_ipv4 must be an IPv4 address string")
    source = IPv4Address(address)
    if source.is_unspecified or source.is_multicast or source.is_loopback or source.is_reserved:
        raise ValueError("source_ipv4 must be the gateway's unicast IPv4 address on that bridge")
    interval = values["interval_seconds"]
    if type(interval) is not int or interval <= MAX_RESPONSE_SECONDS:
        raise ValueError(f"interval_seconds must be a whole number greater than {MAX_RESPONSE_SECONDS}")
    return Settings(lan, source, interval)


def general_query():
    # The only nonzero checksum word is the query type and 10-second response time.
    type_and_response = (0x11 << 8) | (MAX_RESPONSE_SECONDS * 10)
    return struct.pack("!HHI", type_and_response, ~type_and_response & 0xFFFF, 0)


def check_bridge(settings):
    if sys.platform != "linux":
        raise RuntimeError("bridge checks and packet sending require Linux")
    lan, source = settings.interface, str(settings.source_ipv4)
    if not (Path("/sys/class/net") / lan / "bridge").is_dir():
        raise RuntimeError(f"{lan} is not a Linux bridge; no query sent")
    addresses = subprocess.check_output(
        ["ip", "-o", "-4", "addr", "show", "dev", lan], text=True, timeout=5
    )
    if not any(
        len(fields) >= 4 and fields[2] == "inet" and fields[3].split("/")[0] == source
        for fields in (line.split() for line in addresses.splitlines())
    ):
        raise RuntimeError(f"{lan} does not own {source}; no query sent")


def send_query(settings):
    if sys.platform != "linux" or os.geteuid() != 0:
        raise RuntimeError("run the sender as root on the Linux gateway")
    check_bridge(settings)
    lan, source = settings.interface, str(settings.source_ipv4)

    with socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_IGMP) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, lan.encode() + b"\0")
        sock.bind((source, 0))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(source))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 0)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_OPTIONS, ROUTER_ALERT)
        payload = general_query()
        if sock.sendto(payload, (ALL_HOSTS, 0)) != len(payload):
            raise RuntimeError("short IGMP query send")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path, help="path to the JSON settings file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify the local bridge and source without sending")
    mode.add_argument("--print-interval", action="store_true", help="validate JSON and print the timer interval")
    args = parser.parse_args()

    try:
        verify_scripts(Path(__file__).resolve().parent)
        settings = load_settings(args.config)
        if args.print_interval:
            print(settings.interval_seconds)
        elif args.check:
            check_bridge(settings)
            print(f"{settings.interface} owns {settings.source_ipv4}; no query sent")
        else:
            send_query(settings)
            print(f"Sent IGMPv2 General Query on {settings.interface}")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"IGMPv2 workaround ({args.config}): {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
