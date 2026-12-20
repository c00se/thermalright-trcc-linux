#!/usr/bin/env python3
"""Interactive Proxmox VE Thermalright LCD installer. Run on the node."""
import argparse, json, os, re, shutil, subprocess, sys, time
from pathlib import Path

IDS = dict.fromkeys(('87cd:70db','0402:3922'), 'sg')
IDS.update(dict.fromkeys(('87ad:70db','0416:5408','0416:5409'), 'usb'))
IDS.update(dict.fromkeys(('0416:5302','0418:5303','0418:5304','0416:5406'), 'hidraw'))
USB = Path('/sys/bus/usb/devices')
ROOT = Path('/etc/thermalright-lcd')
BIN = Path('/usr/local/libexec/thermalright-pve.py')
TRCC = '/opt/thermalright-lcd/bin/trcc'

def check(ok, msg):
    if not ok:
        raise RuntimeError(msg)

def run(*args, capture=False):
    return subprocess.run(args, text=True, check=True,
                          stdout=subprocess.PIPE if capture else None).stdout

def pct(*args):
    return run('pct', *args, capture=True)

def choose(title, choices):
    check(choices, 'No choices available for ' + title)
    print('\n' + title)
    for i, label in enumerate(choices, 1):
        print(f' {i}) {label}')
    while True:
        value = input('Number or q to quit > ').strip()
        if value.lower() == 'q':
            raise SystemExit
        if value.isdecimal() and 1 <= int(value) <= len(choices):
            return int(value)-1

def read(path):
    return path.read_text().strip()

def scan():
    found = {}
    for d in sorted(USB.glob('[0-9]*-*')):
        if ':' in d.name or not (d/'idVendor').exists():
            continue
        key = (read(d/'idVendor')+':'+read(d/'idProduct')).lower()
        found[d.name] = key
    return found

def nodes(port, key):
    d = USB/port
    kind = IDS[key]
    if kind == 'usb':
        return ['/dev/bus/usb/%03d/%03d' % (int(read(d/'busnum')), int(read(d/'devnum')))]
    cls = 'scsi_generic' if kind == 'sg' else 'hidraw'
    paths = sorted('/dev/'+p.name for p in (Path('/sys/class')/cls).glob(kind+'*')
                   if d.resolve() in p.resolve().parents)
    check(paths and (kind != 'sg' or len(paths)==1),
          f'Expected {kind} device for {port}. Check host driver and cabling. For SCSI check modprobe sg.')
    return paths

def identify(port, key):
    devices = scan()
    check(devices.get(port)==key and list(devices.values()).count(key)==1,
          'LCD missing, moved or duplicate USB ID. Connect one matching LCD.')
    paths = nodes(port, key)
    check(all(Path(p).is_char_device() for p in paths), 'Missing character device')
    return paths

def guard(state):
    check(identify(state['port'],state['key']) == sorted(state['slots'].values()),
          'LCD device numbers changed. Rerun setup on this host before starting the CT.')

def config(ct):
    return dict(line.split(': ',1) for line in pct('config',ct).splitlines() if ': ' in line)

def allocate(conf, paths, old):
    for name, path in old.items():
        check(conf.get(name,'').split(',')[0].removeprefix('path=')==path,
              f'{name} changed outside setup. Review pct config first.')
    free = [f'dev{i}' for i in range(256) if f'dev{i}' not in conf or f'dev{i}' in old]
    check(len(free)>=len(paths),'No free device slots')
    for k,v in conf.items():
        if re.fullmatch('dev[0-9]+',k) and k not in old:
            check(v.split(',')[0].removeprefix('path=') not in paths, f'Already mapped by {k}')
    return dict(zip(free,paths))

INSTALL = """set -eu
. /etc/os-release
case "$ID-$VERSION_ID" in debian-12|debian-13|ubuntu-22.04|ubuntu-24.04) ;; *) echo "Unsupported guest OS"; exit 1;; esac
test -d /run/systemd/system
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3-venv python3-pil fonts-dejavu-core libusb-1.0-0 sg3-utils ffmpeg p7zip-full libxcb-cursor0 libgl1 libegl1 libturbojpeg0 libportaudio2 libxkbcommon0 python3-gi python3-dbus
python3 -m venv /opt/thermalright-lcd
/opt/thermalright-lcd/bin/pip install --no-cache-dir trcc-linux==9.12.9
"""
RENDER = r'''from PIL import Image, ImageDraw, ImageFont
import sys
img = Image.new("RGB",(480,480),"#081622")
draw = ImageDraw.Draw(img)
temp = int(sys.argv[1]) if sys.argv[1] else None
def label(y, text, size, color):
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",size)
    draw.text((240,y),text,font=font,anchor="mm",fill=color)
if len(sys.argv) > 2:
    gpu, load = sys.argv[2:4]
    mint, blue = "#54edd2", "#86bfff"
    def metric(y, name, value, color):
        label(y-48,name,26,color)
        label(y+10,value,66,"white")
    if temp is not None:
        metric(132,"CPU",str(temp)+"°C",mint)
    metric(261 if temp is not None else 194,"GPU",gpu+"°C" if gpu else "—",blue)
    label(356,"GPU LOAD   "+(load+"%" if load else "—"),27,blue)
    draw.rounded_rectangle((112,390,368,404),7,"#203745")
    if load and int(load):
        draw.rounded_rectangle((112,390,112+round(256*int(load)/100),404),7,blue)
else:
    accent = "#ff825c" if temp >= 85 else "#54edd2"
    draw.arc((32,32,448,448),135,405,"#203745",18)
    draw.arc((32,32,448,448),135,135+max(0,min(temp,100))*2.7,accent,18)
    label(141,"CPU",36,accent)
    label(239,str(temp)+"°",120,"white")
    label(343,"CELSIUS",26,accent)
img.save("/run/thermalright.png")
'''

def sensors():
    result = {}
    for d in Path('/sys/class/hwmon').glob('hwmon*'):
        if (d/'name').exists() and read(d/'name') in ('coretemp','k10temp','zenpower','cpu_thermal'):
            for p in sorted(d.glob('temp*_input')):
                label = p.with_name(p.name.replace('_input','_label'))
                name = read(d/'name')+' '+(read(label) if label.exists() else p.stem)
                result[name+' '+str(d.resolve().parent)] = p
    return result

def metric(value, maximum=100, minimum=0, divisor=1):
    try:
        n = round(int(value)/divisor)
        return str(n) if minimum <= n <= maximum else ''
    except (ValueError, TypeError):
        return ''

def optional(path):
    try:
        return read(path)
    except OSError:
        return ''

def gpus(drm=Path('/sys/class/drm')):
    result = {}
    if shutil.which('nvidia-smi'):
        try:
            rows = subprocess.check_output([
                'nvidia-smi','--query-gpu=uuid,name,temperature.gpu,utilization.gpu',
                '--format=csv,noheader,nounits'],text=True,timeout=5,stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            rows = ''
        for line in rows.splitlines():
            parts = [v.strip() for v in line.split(',')]
            if len(parts)==4 and parts[0].startswith('GPU-'):
                uuid,name,temp,load = parts
                result[uuid] = (name,metric(temp,150,-40),metric(load))
    for card in drm.glob('card[0-9]*'):
        if not re.fullmatch(r'card[0-9]+',card.name):
            continue
        dev = (card/'device').resolve()
        for hw in dev.glob('hwmon/hwmon*'):
            driver = optional(hw/'name')
            if driver in ('amdgpu','i915','xe','nouveau'):
                temp = metric(optional(hw/'temp1_input'),150,-40,1000)
                load = metric(optional(dev/'gpu_busy_percent')) if driver=='amdgpu' else ''
                result[str(dev)] = (driver+' '+dev.name,temp,load)
                break
    return {k:v for k,v in result.items() if v[1] or v[2]}

def guest(ct,*args):
    run('pct','exec',ct,'--',*args)

def memory(scope):
    if scope == 'LXC':
        base = Path('/sys/fs/cgroup')
        current = optional(base/'memory.current')
        limit = optional(base/'memory.max')
        if current.isdecimal():
            return [int(current),int(limit) if limit.isdecimal() else None]
    fields = {}
    for line in optional(Path('/proc/meminfo')).splitlines():
        k,_,v = line.partition(':')
        if k in ('MemTotal','MemAvailable'):
            fields[k] = int(v.split()[0])*1024
    if len(fields)==2:
        return [fields['MemTotal']-fields['MemAvailable'],fields['MemTotal']]
    return [None,None]

def telemetry(drm=Path('/sys/class/drm')):
    def number(raw, scale=1):
        try:
            value = float(raw)*scale
            return round(value) if 0 <= value < 2**60 else None
        except (ValueError, TypeError):
            return None
    cards = {}
    if shutil.which('nvidia-smi'):
        try:
            output = subprocess.check_output(['nvidia-smi',
                '--query-gpu=uuid,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw',
                '--format=csv,noheader,nounits'],text=True,timeout=5,stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            output = ''
        for row in output.splitlines():
            cols = [x.strip() for x in row.split(',')]
            if len(cols)==6 and cols[0].startswith('GPU-'):
                uid,temp,load,used,total,power = cols
                cards[uid] = ['NVIDIA',number(temp),number(load),number(used,2**20),
                              number(total,2**20),number(power)]
    for card in sorted(drm.glob('card[0-9]*')):
        if not re.fullmatch(r'card[0-9]+',card.name):
            continue
        dev = (card/'device').resolve()
        hw = next((h for h in dev.glob('hwmon/hwmon*') if optional(h/'name')=='amdgpu'),None)
        if hw is None and optional(dev/'vendor')!='0x1002':
            continue
        temp = watts = None
        if hw:
            temp = number(optional(hw/'temp1_input'),0.001)
            watts = number(optional(hw/'power1_average') or optional(hw/'power1_input'),1e-6)
        cards[dev.name] = ['AMD',temp,number(optional(dev/'gpu_busy_percent')),
            number(optional(dev/'mem_info_vram_used')),number(optional(dev/'mem_info_vram_total')),watts]
    return cards

def dashboard(temp, ram, cards, page):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new('RGB',(480,480),'#081622')
    draw = ImageDraw.Draw(img)
    white,muted,mint = '#f5fafb','#aac1d0','#54edd2'
    def text(x,y,s,size,color=white,width=380):
        while True:
            font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',size)
            if draw.textlength(s,font=font)<=width or size<=14:
                break
            size -= 1
        draw.text((x,y),s,font=font,anchor='mm',fill=color)
    def value(v,suffix):
        return '—' if v is None else str(v)+suffix
    def mem(pair):
        a,b = ['—' if x is None else f'{x/2**30:.1f}' for x in pair]
        return f'{a} / {b} GiB'
    def bar(y,pct,color):
        draw.rounded_rectangle((105,y,375,y+11),5,'#243a49')
        if pct:
            draw.rounded_rectangle((105,y,105+min(270,round(2.7*pct)),y+11),5,color)
    text(240,60,'CPU   '+value(temp,'°C'),35,mint,245)
    text(240,111,ram[0]+' RAM   '+mem(ram[1]),25,white,335)
    ordered = sorted(cards.items(),key=lambda kv:(kv[1][0]!='NVIDIA',kv[0]))
    if not ordered:
        text(240,248,'GPU data unavailable',30,muted)
        return img
    index = page % len(ordered)
    _,(vendor,t,load,used,total,power) = ordered[index]
    accent = '#b8ed72' if vendor=='NVIDIA' else '#ff977e'
    text(240,175,f'{vendor}    {index+1}/{len(ordered)}',32,accent)
    for x,name,v in [(112,'TEMP',value(t,'°C')),(240,'LOAD',value(load,'%')),(368,'POWER',value(power,' W'))]:
        text(x,226,name,21,muted)
        text(x,268,v,36,white,120)
    text(240,323,'VRAM USED',21,muted)
    text(240,361,mem([used,total]),32,white,335)
    bar(396,100*used/total if total and used is not None else None,accent)
    return img

def combine(cards,local):
    for uid,values in local.items():
        fallback = cards.get(uid,[None]*6)
        cards[uid] = [x if x is not None else y for x,y in zip(values,fallback)]
    return cards

def multi_frame(ct,s,temp,page):
    import inspect
    scope = s['dashboard']
    # The guest reads its own hardware. Only host readings travel into the guest.
    data = [int(temp) if temp else None,scope,memory(scope) if scope=='HOST' else None,
            telemetry(),page]
    code = 'import sys,json,subprocess,re,shutil\nfrom pathlib import Path\n'
    code += '\n'.join(inspect.getsource(f) for f in (read,optional,memory,telemetry,dashboard,combine))
    code += """
temp,scope,ram,cards,page = json.loads(sys.argv[1])
cards = combine(cards,telemetry())
dashboard(temp,[scope,ram or memory(scope)],cards,page).save('/run/thermalright.png')
"""
    guest(ct,'python3','-c',code,json.dumps(data))

def frame(ct, s, page=0):
    guard(s)
    temp = ''
    if s['sensor']:
        p = sensors().get(s['sensor'])
        check(p, 'CPU sensor unavailable. Rerun setup.')
        temp = metric(read(p),150,-40,1000)
        check(temp, 'Invalid CPU sensor reading')
    if s.get('dashboard'):
        multi_frame(ct,s,temp,page)
    else:
        values = [temp]
        if s.get('gpu'):
            values.extend(gpus().get(s['gpu'],('', '', ''))[1:])
        guest(ct,'python3','-c',RENDER,*values)
    guest(ct,'env','QT_QPA_PLATFORM=offscreen',TRCC,'display','send-image',s['key'],'/run/thermalright.png')

def service(ct, s):
    page = 0
    while True:
        if pct('status',ct).strip()=='status: running':
            frame(ct,s,page)
            page += 1
        time.sleep(10)

def write_unit(ct, state):
    folder = Path('/etc/systemd/system')
    drop = folder/f'pve-container@{ct}.service.d'
    drop.mkdir(exist_ok=True)
    (drop/'thermalright.conf').write_text(f'[Service]\nExecStartPre=/usr/bin/python3 {BIN} --guard {ct}\n')
    unit = folder/f'thermalright-lcd-{ct}.service'
    if state['sensor'] or state.get('gpu') or state.get('dashboard'):
        unit.write_text(f"""[Unit]
Description=Thermalright sensor display for CT {ct}
After=pve-cluster.service
[Service]
ExecStart=/usr/bin/python3 {BIN} --monitor {ct}
Restart=on-failure
RestartSec=30
[Install]
WantedBy=multi-user.target
""")
    run('systemctl','daemon-reload')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run',action='store_true')
    parser.add_argument('--remove',action='store_true',help='Remove managed mappings and host services')
    parser.add_argument('--guard',type=int,help=argparse.SUPPRESS)
    parser.add_argument('--monitor',type=int,help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.guard or args.monitor:
        ct = str(args.guard or args.monitor)
        s = json.loads(read(ROOT/(ct+'.json')))
        return guard(s) if args.guard else service(ct,s)
    check(os.geteuid()==0 and shutil.which('pct'),'Run as root on the Proxmox VE node with pct.')
    rows = [l for l in pct('list').splitlines() if re.match(r'^\s*\d+\s',l)]
    ct = rows[choose('Choose a trusted, dedicated LXC (ID, status, name)',rows)].split()[0]
    conf = config(ct)
    check(conf.get('ostype') in ('debian','ubuntu') and not conf.get('lock') and conf.get('template')!='1',
          'Choose an unlocked Debian or Ubuntu container.')
    file = ROOT/(ct+'.json')
    old = json.loads(read(file))['slots'] if file.exists() else {}
    unit = f'thermalright-lcd-{ct}.service'
    unit_path = Path('/etc/systemd/system')/unit
    dropin = Path(f'/etc/systemd/system/pve-container@{ct}.service.d/thermalright.conf')
    if args.remove:
        check(old,'No managed LCD on this CT.')
        allocate(conf,[],old)
        print(f'Remove {old} and host services for CT {ct}. Running CT will restart. Guest software stays.')
        if args.dry_run or input(f'Type {ct} to remove > ').strip()!=ct:
            return
        running = pct('status',ct).strip()=='status: running'
        if unit_path.exists():
            run('systemctl','disable','--now',unit)
        if running:
            run('pct','shutdown',ct,'--timeout','60')
        check(pct('status',ct).strip()=='status: stopped','CT must be stopped')
        allocate(config(ct),[],old)
        run('pct','set',ct,'--delete',','.join(old))
        dropin.unlink(missing_ok=True)
        unit_path.unlink(missing_ok=True)
        run('systemctl','daemon-reload')
        file.unlink()
        if running:
            run('pct','start',ct)
        return
    devices = scan()
    ports = [p for p,k in devices.items() if k in IDS]
    check(ports,'No supported Thermalright LCD found. USB IDs seen: '+', '.join(devices.values()))
    port = ports[choose('Choose LCD',[f'{p}  {devices[p]}  {IDS[devices[p]]}' for p in ports])]
    key = devices[port]
    paths = identify(port,key)
    slots = allocate(conf, paths, old)
    available = sensors()
    cards = gpus()
    modes = ['All NVIDIA + AMD cards and RAM' + (' + CPU' if available else '')]
    if cards and available:
        modes.append('CPU + GPU')
    if available:
        modes.append('CPU')
    if cards:
        modes.append('GPU')
    else:
        print('No host GPU readings. All-cards mode also checks the LXC.')
    modes.append('Teal test only')
    mode = modes[choose('Display mode',modes)] if len(modes)>1 else modes[0]
    sensor = gpu = scope = None
    if mode.startswith('All'):
        scope = ['LXC','HOST'][choose('RAM source',['Selected LXC','Proxmox host'])]
    if 'CPU' in mode:
        sensor = list(available)[choose('Select CPU sensor',[f'{n}  {int(read(p))/1000:.1f} °C' for n,p in available.items()])]
    if 'GPU' in mode:
        labels = [f"{name} [{k}]  {t or '—'} °C  {u or '—'} % load" for k,(name,t,u) in cards.items()]
        gpu = list(cards)[choose('Select host GPU',labels)]
    state = dict(port=port,key=key,slots=slots,sensor=sensor,gpu=gpu,dashboard=scope)
    print('Selected display:',mode)
    print(f'CT {ct} will be shut down if running, then started. Install guest packages and TRCC Linux 9.12.9.')
    print('Host startup guard will block this CT if LCD is absent or renumbered. Rerun to refresh.')
    print(json.dumps(state,indent=2))
    if args.dry_run or input(f'Type {ct} to apply > ').strip()!=ct:
        return
    ROOT.mkdir(mode=0o700,exist_ok=True)
    backup = ROOT/f'{ct}-{time.time_ns()}.conf'
    shutil.copyfile(f'/etc/pve/lxc/{ct}.conf',backup)
    print('Saved configuration to',backup)
    if file.exists() and unit_path.exists():
        run('systemctl','disable','--now',unit)
    if pct('status',ct).strip()=='status: running':
        run('pct','shutdown',ct,'--timeout','60')
    check(pct('status',ct).strip()=='status: stopped','CT must be stopped')
    guard(state)
    check(config(ct)==conf,'Configuration changed. Review and rerun.')
    BIN.parent.mkdir(parents=True,exist_ok=True)
    if Path(__file__).resolve()!=BIN:
        shutil.copyfile(__file__,BIN)
    if file.exists():
        shutil.copyfile(file,backup.with_suffix('.json'))
    opts = []
    for k,v in slots.items():
        opts.extend(['--'+k,'path='+v+',mode=0600'])
    removed = old.keys()-slots.keys()
    if removed:
        opts.extend(['--delete',','.join(sorted(removed))])
    run('pct','set',ct,*opts)
    file.write_text(json.dumps(state))
    write_unit(ct,state)
    if not (sensor or gpu or scope) and unit_path.exists():
        unit_path.unlink()
        run('systemctl','daemon-reload')
    run('pct','start',ct)
    for _ in range(30):
        if subprocess.run(['pct','exec',ct,'--','test','-d','/run/systemd/system']).returncode==0:
            break
        time.sleep(1)
    for p in paths:
        guest(ct,'test','-c',p)
    guest(ct,'bash','-c',INSTALL)
    guard(state)
    guest(ct,'env','QT_QPA_PLATFORM=offscreen',TRCC,'detect')
    guest(ct,'env','QT_QPA_PLATFORM=offscreen',TRCC,'display','color',key,'#14b8a6')
    if sensor or gpu or scope:
        time.sleep(2)
        frame(ct,state)
        run('systemctl','enable','--now',unit)
    print('Commands completed. Check the LCD for '+mode+'.')

if __name__=='__main__':
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.CalledProcessError, EOFError, KeyboardInterrupt) as e:
        sys.exit(f'Setup stopped. {e}')
