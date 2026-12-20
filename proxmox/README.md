# Thermalright LCD on Proxmox VE

Copy thermalright.py to the node with the USB cable attached. Use the node shell as root. Choose a dedicated, trusted, existing systemd LXC with internet access, several GB free and Debian 12/13 or Ubuntu 22.04/24.04. Use a recent Proxmox VE release with pct devN passthrough. Back up the CT before changing it.

    python3 thermalright.py --dry-run
    python3 thermalright.py

Choose the CT by number, then the display and optional host CPU sensor and GPU. Prefer Package id 0 on Intel or Tctl on AMD if available. Type the selected CT ID to apply. The script gracefully shuts down a running guest, then starts the guest even if initially stopped. It leaves the CT's existing onboot setting alone. It uses the first free devN slots, installs apt packages and trcc-linux 9.12.9 from PyPI in /opt/thermalright-lcd inside the guest, and tests teal. Live mode then sends a square image roughly every 10 seconds. preview.png shows simulated data. Non-square panels may stretch the image. This controls the LCD only.

## Check and maintain

Replace 112 with your chosen CT ID.

    pct config 112
    pct exec 112 -- /opt/thermalright-lcd/bin/trcc detect
    journalctl -u thermalright-lcd-112.service -n 50
    journalctl -u pve-container@112.service -n 50

The first service runs on the node only in live mode. The second has a local startup check in both modes. If the LCD disappears or device numbering changes, normal systemd startup is blocked to avoid passing through a different device. Stop the CT before unplugging USB hardware. Rerun setup to refresh mappings. Avoid migrating the CT or restoring it elsewhere with these mappings. The guard, state and service are node-local. Do not assign this device to another guest.

If setup fails, inspect the printed error and CT status. Changes are not automatically rolled back. The node stores config backups and mapping records in /etc/thermalright-lcd. Rerun after correcting the problem. For missing SCSI nodes check the sg module on the node. Some panels need additional driver access and may fail in an unprivileged CT. Do not grant the whole USB bus or disable AppArmor to troubleshoot.

    python3 thermalright.py --remove

This removes recorded mappings and per-CT host services, restarting a running CT. It leaves guest packages, the Python environment, backups and shared host helper /usr/local/libexec/thermalright-pve.py in place. Removal works without the cooler attached.

Supports the LCD USB IDs listed in thermalright.py from https://pypi.org/project/trcc-linux/9.12.9/ . LED-only devices and duplicate matching IDs are excluded. Run python3 -m unittest locally for simulated checks. Hardware testing is still required.

## Single GPU display

Rerun the updated installer and select CPU + GPU or GPU, then choose one detected GPU. The host reads NVIDIA temperature and utilization using nvidia-smi, or amdgpu temperature and gpu_busy_percent using sysfs. For i915, xe and nouveau it checks for a temp1_input sensor only. Available metrics depend on the driver. No GPU drivers are installed and no GPU device is mapped to the LXC.

Only GPUs with readable metrics appear. A GPU assigned exclusively to a VM may be invisible to the host. A dash means unavailable. Zero means a measured zero. Selection uses the NVIDIA UUID or sysfs device path. Rerun setup if the device identity changes. gpu-preview.png shows simulated readings.

## NVIDIA and AMD together

Choose All NVIDIA + AMD cards and RAM, then LXC or host RAM and a CPU sensor if available. The selection works even when only the container has nvidia-smi. Setup restarts the selected CT, so schedule around GPU workloads. It does not change existing GPU mappings. The guest needs access to nvidia-smi for NVIDIA metrics if unavailable on the host, and the amdgpu sysfs files must be readable on at least one side.

Each page displays one GPU for approximately ten seconds, with CPU temperature and RAM on every page. The monitor combines all visible NVIDIA and AMD cards from host and guest, preferring guest readings for matching NVIDIA UUIDs and AMD PCI addresses. This includes host cards outside the guest. GPU metrics are device-wide. Missing values show a dash. NVIDIA power and AMD average or instantaneous power depend on driver support. AMD APU power may include the CPU. VRAM and RAM are shown in GiB. LXC RAM uses cgroup v2 memory.current (including cache) and memory.max, with a dash for unlimited. If unavailable, the guest attempts /proc/meminfo, which may reflect host memory without LXCFS. Host RAM is total minus available. The two-page preview uses sample data.
