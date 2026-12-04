"""Provision only the owned PipeTask staging VM; never migrate production.

Preflight checks all service quotas before creating anything. Every successful
mutation is journalled so an interrupted run can resume without guessing which
same-name resource is ours. Ambiguous creation is retained for operator review.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent
OWNER = "CanDIAPL PipeTask staging"


class ProvisionError(RuntimeError):
    pass


def field(obj, *names):
    normalized = {re.sub(r"[ _-]", "", str(k)).lower(): v for k, v in obj.items()}
    for name in names:
        key = re.sub(r"[ _-]", "", name).lower()
        if key in normalized:
            return normalized[key]
    return None


def exact(items, name, label):
    matches = [item for item in items if field(item, "Name") == name]
    if len(matches) != 1:
        raise ProvisionError(f"Expected exactly one {label} named {name}; found {len(matches)}.")
    return matches[0]


def assert_quota(rows, resource, required):
    row = next((r for r in rows if str(field(r, "Resource")).replace("-", "_") == resource), None)
    if row is None:
        raise ProvisionError(f"Missing authoritative usage for {resource}.")
    try:
        limit = int(field(row, "Limit"))
        used = int(field(row, "In Use"))
        reserved = int(field(row, "Reserved") or 0)
    except (TypeError, ValueError) as exc:
        raise ProvisionError(f"Unusable authoritative usage for {resource}.") from exc
    if limit >= 0 and limit - used - reserved < required:
        raise ProvisionError(f"Insufficient {resource}: {required} required, {limit-used-reserved} available (limit {limit}, used {used}).")


def private_path(path):
    """Only change permissions on our staging files, never the parent config."""
    if os.name == "nt":
        principal = subprocess.check_output(["whoami"], text=True).strip()
        result = subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r",
                                 f"{principal}:(F)", "SYSTEM:(F)", "Administrators:(F)"],
                                capture_output=True, text=True)
        if result.returncode:
            raise ProvisionError("Could not protect the staging configuration file.")
    else:
        path.chmod(0o700 if path.is_dir() else 0o600)


class Provisioner:
    def __init__(self, args):
        self.args = args
        self.site = json.loads(HERE.joinpath("site.json").read_text())
        self.config = Path(args.config_directory).resolve()
        # A typo cannot turn this script into a production-state editor.
        if self.config.name != "pipetask-staging":
            raise ProvisionError("The configuration directory must end in pipetask-staging.")
        self.state_path = self.config / "state.json"
        self.key = self.config / "pipetask-staging-ed25519"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        if self.state and (self.state.get("environment") != "staging" or
                           self.state.get("project_id") != self.site["expected_project_id"]):
            raise ProvisionError("Staging state belongs to a different environment/project.")
        credentials = json.loads(Path(args.credentials).read_text())
        if credentials.get("project_id") != self.site["expected_project_id"]:
            raise ProvisionError("Credentials do not belong to the reviewed Arbutus project.")
        self.env = dict(os.environ)
        for name in list(self.env):
            if name.startswith("OS_"):
                del self.env[name]
        self.env.update(OS_AUTH_TYPE="v3applicationcredential", OS_AUTH_URL=credentials["auth_url"],
                        OS_APPLICATION_CREDENTIAL_ID=credentials["application_credential_id"],
                        OS_APPLICATION_CREDENTIAL_SECRET=credentials["application_credential_secret"],
                        OS_REGION_NAME=credentials["region_name"], OS_INTERFACE="public",
                        OS_IDENTITY_API_VERSION="3", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        self.secret_values = [credentials["application_credential_id"], credentials["application_credential_secret"]]
        if not Path(args.jump_ssh_config).is_file():
            raise ProvisionError("A protected existing SSH jump configuration is required.")

    def call(self, *arguments, json_output=True):
        command = [self.args.openstack, *map(str, arguments)]
        if json_output:
            command += ["-f", "json"]
        result = subprocess.run(command, env=self.env, capture_output=True, text=True,
                                encoding="utf-8", timeout=180)
        if result.returncode:
            message = result.stderr.strip() or "OpenStack request failed."
            for secret in self.secret_values:
                message = message.replace(secret, "[REDACTED]")
            raise ProvisionError(message)
        return json.loads(result.stdout) if json_output else result.stdout

    def save(self, **fields):
        self.state.update(fields)
        self.config.mkdir(parents=True, exist_ok=True)
        private_path(self.config)
        temporary = self.config / "state.pending.json"
        temporary.write_text(json.dumps(self.state, indent=2) + "\n", encoding="utf-8")
        private_path(temporary)
        temporary.replace(self.state_path)
        private_path(self.state_path)

    def inventory(self):
        flavors = self.call("flavor", "list")
        flavor = exact(flavors, self.site["flavor_name"], "flavor")
        if int(field(flavor, "VCPUs")) < 4 or int(field(flavor, "RAM")) < 8192:
            raise ProvisionError("Selected flavor is below the reviewed staging floor.")
        image = exact(self.call("image", "list"), self.site["image_name"], "Ubuntu image")
        networks = self.call("network", "list")
        network = exact(networks, self.site["network_name"], "private network")
        group = self.call("security", "group", "show", self.site["security_group_id"])
        if field(group, "name") != "candiapl-apps-sg":
            raise ProvisionError("Reviewed existing application security group changed identity.")
        rules = self.call("security", "group", "rule", "list", self.site["security_group_id"])
        default_group = "0ee34206-e8e4-4bdf-aa75-16744a4cf194"
        for permitted_port in (22, 8000):
            if not any(str(field(r, "Port Range")) in {str(permitted_port), f"{permitted_port}:{permitted_port}"}
                       and field(r, "Remote Security Group") == default_group
                       and field(r, "Direction") == "ingress" for r in rules):
                raise ProvisionError(f"Existing group no longer permits the production jump/proxy port {permitted_port}.")
        resources = {
            "server_id": (self.call("server", "list"), self.site["server_name"]),
            "volume_id": (self.call("volume", "list"), self.site["volume_name"]),
            "port_id": (self.call("port", "list"), self.site["port_name"]),
        }
        for state_key, (items, name) in resources.items():
            matches = [item for item in items if field(item, "Name") == name]
            expected = self.state.get(state_key)
            if len(matches) > 1 or (matches and field(matches[0], "ID") != expected) or (expected and not matches):
                raise ProvisionError(f"Ambiguous/unowned {name}; refusing automatic adoption or recreation.")
        volume_type = self.site["volume_type"]
        exact(self.call("volume", "type", "list"), volume_type, "volume type")
        if self.state.get("volume_id"):
            existing = self.call("volume", "show", self.state["volume_id"])
            actual_type = field(existing, "type", "volume_type")
            if actual_type != volume_type:
                raise ProvisionError(f"Existing staging volume type is {actual_type!r}, expected {volume_type}. "
                                     "Plan and perform a separate, backed-up migration; this provisioner will not modify it.")
        missing = lambda key: int(not self.state.get(key))
        quotas = self.call("quota", "show", "--usage")
        volume_quotas = self.call("quota", "show", "--volume", "--usage")
        network_quotas = self.call("quota", "show", "--network", "--usage")
        requirements = {"cores": 4*missing("server_id"), "ram": int(field(flavor, "RAM"))*missing("server_id"),
                        "instances": missing("server_id"), "volumes": missing("volume_id"),
                        "gigabytes": self.site["volume_size_gib"]*missing("volume_id")}
        if missing("volume_id"):
            requirements.update({f"volumes_{volume_type}": 1,
                                 f"gigabytes_{volume_type}": self.site["volume_size_gib"]})
        requirements.update({"ports": missing("port_id")})
        errors = []
        for resource, required in requirements.items():
            try:
                rows = network_quotas if resource in {"ports", "security_groups", "security_group_rules"} else volume_quotas if resource in {"volumes", "gigabytes", f"volumes_{volume_type}", f"gigabytes_{volume_type}"} else quotas
                assert_quota(rows, resource, required)
            except ProvisionError as exc:
                errors.append(str(exc))
        report = {"project_id": self.site["expected_project_id"], "environment": "staging",
                  "flavor": self.site["flavor_name"], "volume_type": volume_type, "requirements": requirements,
                  "quota_errors": errors, "ready": not errors}
        if self.args.preflight:
            print(json.dumps(report, indent=2))
        if errors:
            raise ProvisionError(" | ".join(errors))
        return flavor, image, network

    def created(self, state_key, *arguments):
        if self.state.get(state_key):
            return self.state[state_key]
        # Do not retry creates with an uncertain result. Save the intent first.
        pending = self.state.get("pending_creation")
        if pending:
            raise ProvisionError(f"Unresolved creation {pending}; reconcile it before resuming.")
        self.save(pending_creation=state_key)
        resource = self.call(*arguments)
        identifier = field(resource, "ID")
        if not identifier:
            raise ProvisionError(f"Create returned no ID for {state_key}; intent remains unresolved.")
        self.save(**{state_key: identifier}, pending_creation=None)
        return identifier

    def provision(self):
        flavor, image, network = self.inventory()
        if self.args.preflight:
            return
        self.save(environment="staging", project_id=self.site["expected_project_id"],
                  operation_id=self.state.get("operation_id") or str(uuid.uuid4()),
                  public_origin=self.site["public_origin"], security_group_id=self.site["security_group_id"],
                  public_proxy_ipv4=self.site["public_proxy_ipv4"])
        if not self.key.exists():
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "candiapl-pipetask-staging", "-f", str(self.key)], check=True)
            private_path(self.key)
        keypairs = self.call("keypair", "list")
        matching_keys = [key for key in keypairs if field(key, "Name") == self.site["keypair_name"]]
        if matching_keys:
            public = self.call("keypair", "show", "--public-key", self.site["keypair_name"], json_output=False)
            if public.split()[:2] != self.key.with_suffix(".pub").read_text().split()[:2]:
                raise ProvisionError("Staging keypair differs from the dedicated private key.")
        else:
            self.call("keypair", "create", "--public-key", self.key.with_suffix(".pub"), self.site["keypair_name"])
        # Reuse the reviewed group unchanged. UFW on the new VM restricts its
        # admitted group traffic further to the one production jump/proxy IP.
        sg = self.site["security_group_id"]
        volume = self.created("volume_id", "volume", "create", "--size", self.site["volume_size_gib"], "--type", self.site["volume_type"], "--image", field(image, "ID"),
                              "--bootable", "--description", OWNER, "--property", "candiapl_environment=staging", self.site["volume_name"])
        for _ in range(90):
            volume_info = self.call("volume", "show", volume)
            volume_status = field(volume_info, "Status")
            if volume_status in {"available", "in-use"}:
                break
            if "error" in str(volume_status).lower():
                raise ProvisionError(f"Staging volume entered {volume_status}.")
            time.sleep(2)
        else:
            raise ProvisionError("Staging volume did not become available.")
        actual_type = field(volume_info, "type", "volume_type")
        if actual_type != self.site["volume_type"]:
            raise ProvisionError(f"Staging volume has unexpected type {actual_type!r}; reconcile it manually before continuing.")
        self.save(volume_type=actual_type, volume_size_gib=self.site["volume_size_gib"])
        port = self.created("port_id", "port", "create", "--network", field(network, "ID"),
                            "--security-group", sg, "--description", OWNER, "--tag", "candiapl-pipetask-staging", self.site["port_name"])
        server = self.created("server_id", "server", "create", "--flavor", field(flavor, "ID"), "--volume", volume,
                              "--port", port, "--key-name", self.site["keypair_name"], "--user-data", HERE / "cloud-init.yaml",
                              "--property", "managed_by=candiapl-pipetask-staging", "--property", "environment=staging",
                              "--tag", "candiapl-pipetask-staging", "--wait", self.site["server_name"])
        port_info = self.call("port", "show", port)
        fixed = field(port_info, "fixed_ips")
        addresses = [item.get("ip_address") for item in fixed] if isinstance(fixed, list) else re.findall(r"ip_address=['\"]([^'\"]+)", str(fixed))
        addresses = [value for value in addresses if value and ipaddress.ip_address(value).version == 4]
        if len(addresses) != 1:
            raise ProvisionError("Staging port has no unique private IPv4.")
        ipv4 = addresses[0]
        if sorted(field(port_info, "security_group_ids") or []) != [sg]:
            raise ProvisionError("PipeTask port must have only the reviewed application security group.")
        self.save(private_ipv4=ipv4, flavor_name=self.site["flavor_name"])
        self.pin_host_key(server, ipv4)
        print(json.dumps({"environment": "staging", "server_id": server, "private_ipv4": ipv4,
                          "tool_url": self.site["public_origin"] + "/launch/pipetask/",
                          "ssh_config": str(self.config / "ssh-config")}, indent=2))

    def pin_host_key(self, server, ipv4):
        for _ in range(120):
            console = self.call("console", "log", "show", server, json_output=False)
            matches = re.findall(r"CANDIAPL_PIPETASK_HOST_KEY_ED25519_PUBLIC=(ssh-ed25519 [A-Za-z0-9+/=]+)", console)
            if matches:
                if len(set(matches)) != 1:
                    raise ProvisionError("Conflicting host keys in authenticated staging console.")
                host_key = matches[0]
                break
            time.sleep(3)
        else:
            raise ProvisionError("Staging cloud-init host key is not yet available; resume later.")
        known = self.config / "known-hosts"
        known.write_text(f"{ipv4} {host_key}\n", encoding="utf-8")
        private_path(known)
        config = self.config / "ssh-config"
        jump_config = Path(self.args.jump_ssh_config).resolve()
        # OpenSSH applies stricter ACL checks to Include files than to an
        # explicitly supplied -F file. Resolve only the reviewed jump alias and
        # reference its existing protected key; never copy its key or alter it.
        effective = subprocess.check_output(["ssh", "-G", "-F", str(jump_config), "mmp-jump"], text=True)
        settings = {}
        for line in effective.splitlines():
            name, _, value = line.partition(" ")
            if name in {"hostname", "user", "identityfile", "userknownhostsfile"}:
                if name in settings:
                    raise ProvisionError("The reviewed jump alias has ambiguous SSH settings.")
                settings[name] = value.strip()
        if settings.get("hostname") != self.site["public_proxy_ipv4"] or settings.get("user") != "ubuntu":
            raise ProvisionError("The reviewed jump alias no longer identifies the existing MMP edge.")
        identity = Path(settings["identityfile"]).resolve()
        jump_known = Path(settings["userknownhostsfile"]).resolve()
        if not identity.is_file() or not jump_known.is_file():
            raise ProvisionError("The reviewed jump key/known-hosts reference is unavailable.")
        jump = f'Host mmp-jump\n  HostName {settings["hostname"]}\n  User ubuntu\n  IdentityFile "{identity.as_posix()}"\n  UserKnownHostsFile "{jump_known.as_posix()}"\n  IdentitiesOnly yes\n  StrictHostKeyChecking yes\n  BatchMode yes\n'
        config.write_text(jump + f'Host pipetask-staging\n  HostName {ipv4}\n  User ubuntu\n  IdentityFile "{self.key.as_posix()}"\n  UserKnownHostsFile "{known.as_posix()}"\n  IdentitiesOnly yes\n  StrictHostKeyChecking yes\n  ProxyJump mmp-jump\n  BatchMode yes\n', encoding="utf-8")
        private_path(config)
        self.save(host_key_ed25519=host_key, host_key_verified_via="authenticated-openstack-console")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openstack", default="openstack")
    parser.add_argument("--credentials", required=True, help="Protected application-credential JSON; never printed.")
    default_config = Path(os.environ.get("CANDIAPL_CONFIG_DIR") or
                          (str(Path(os.environ["APPDATA"]) / "candiapl") if os.name == "nt" else str(Path.home() / ".config/candiapl")))
    parser.add_argument("--config-directory", default=str(default_config / "arbutus/pipetask-staging"))
    parser.add_argument("--jump-ssh-config", required=True)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    try:
        Provisioner(args).provision()
    except (ProvisionError, subprocess.SubprocessError, OSError) as exc:
        print(f"Staging provisioning stopped: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
