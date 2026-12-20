import unittest, tempfile, subprocess, sys, json
from pathlib import Path
from unittest.mock import patch
import thermalright as t

class Setup(unittest.TestCase):
    def test_slots(self):
        self.assertEqual(t.allocate({'dev0':'/dev/dri'},['/dev/sg2'],{}),{'dev1':'/dev/sg2'})
        with self.assertRaises(RuntimeError):
            t.allocate({'dev0':'path=/dev/sg1'},[],{'dev0':'/dev/sg2'})
        with self.assertRaises(RuntimeError):
            t.allocate({'dev0':'path=/dev/sg1'},['/dev/sg1'],{})

    def test_usb(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(t,'USB', Path(tmp)):
            p = Path(tmp)/'1-3'
            p.mkdir()
            for name,v in dict(idVendor='87ad',idProduct='70db',busnum='1',devnum='7').items():
                (p/name).write_text(v)
            self.assertEqual(t.scan(),{'1-3':'87ad:70db'})
            self.assertEqual(t.nodes('1-3','87ad:70db'),['/dev/bus/usb/001/007'])
            with patch.object(Path,'is_char_device',return_value=True), self.assertRaises(RuntimeError):
                t.guard(dict(port='1-3',key='87ad:70db',slots={'dev0':'/dev/bus/usb/001/008'}))

    def test_duplicate(self):
        with patch.object(t,'scan',return_value={'1-1':'0402:3922','2-2':'0402:3922'}),self.assertRaises(RuntimeError):
            t.identify('1-1','0402:3922')

    def test_scripts(self):
        subprocess.run(['bash','-n','-c',t.INSTALL],check=True)
        compile(t.RENDER,'render','exec')

    def test_wizard(self):
        answers={'list':'VMID Status Name\n101 running other\n112 stopped lcd','config':'ostype: debian\ndev0: /dev/dri','status':'status: stopped'}
        with tempfile.TemporaryDirectory() as tmp, patch.object(t,'ROOT',Path(tmp)), patch.object(t,'BIN',Path(tmp)/'installer'), patch.object(t.os,'geteuid',return_value=0), patch.object(t.shutil,'which',return_value='pct'), patch.object(t.shutil,'copyfile'), patch.object(t,'pct',side_effect=lambda cmd,*args:answers[cmd]), patch.object(t,'scan',return_value={'1-3':'87ad:70db'}), patch.object(t,'identify',return_value=['/dev/bus/usb/001/007']), patch.object(t,'gpus',return_value={}), patch.object(t,'sensors',return_value={}), patch.object(t,'write_unit'), patch.object(t,'run') as run, patch.object(t.subprocess,'run') as proc:
            proc.return_value.returncode=0
            with patch.object(sys,'argv',['setup','--dry-run']), patch('builtins.input',side_effect=['2','1','2']):
                t.main()
            run.assert_not_called()
            with patch.object(sys,'argv',['setup']), patch('builtins.input',side_effect=['2','1','2','112']):
                t.main()
            run.assert_any_call('pct','set','112','--dev1','path=/dev/bus/usb/001/007,mode=0600')
            self.assertEqual(json.loads((Path(tmp)/'112.json').read_text())['key'],'87ad:70db')


class GPU(unittest.TestCase):
    def test_nvidia(self):
        with tempfile.TemporaryDirectory() as d, patch.object(t.shutil,'which',return_value='nvidia-smi'), patch.object(t.subprocess,'check_output',return_value='GPU-a, RTX A, 55, 0\nGPU-b, RTX B, N/A, 92'):
            self.assertEqual(t.gpus(Path(d)),{'GPU-a':('RTX A','55','0'),'GPU-b':('RTX B','','92')})

    def test_amd(self):
        with tempfile.TemporaryDirectory() as d, patch.object(t.shutil,'which',return_value=None):
            dev = Path(d)/'card0/device'
            hw = dev/'hwmon/hwmon1'
            hw.mkdir(parents=True)
            (hw/'name').write_text('amdgpu')
            (hw/'temp1_input').write_text('56500')
            (dev/'gpu_busy_percent').write_text('78')
            self.assertEqual(t.gpus(Path(d))[str(dev)][1:],('56','78'))

    def test_missing_gpu(self):
        with patch.object(t,'guard'), patch.object(t,'guest') as guest, patch.object(t,'gpus',return_value={}):
            t.frame('112',dict(sensor=None,gpu='GPU-a',key='87ad:70db'))
            guest.assert_any_call('112','python3','-c',t.RENDER,'','','')
class Dual(unittest.TestCase):
    def test_dual(self):
        with tempfile.TemporaryDirectory() as d, patch.object(t.shutil,'which',return_value='nvidia-smi'), patch.object(t.subprocess,'check_output',return_value='GPU-a, 66, 0, 512, 8192, 101.4'):
            dev = Path(d)/'card1/device'
            hw = dev/'hwmon/hwmon1'
            hw.mkdir(parents=True)
            for name,v in dict(name='amdgpu',temp1_input='54000',power1_average='88000000').items():
                (hw/name).write_text(v)
            for name,v in dict(mem_info_vram_used=2**30,mem_info_vram_total=8*2**30,gpu_busy_percent=34).items():
                (dev/name).write_text(str(v))
            cards=t.telemetry(Path(d))
            self.assertEqual(cards,{'GPU-a':['NVIDIA',66,0,2**29,8*2**30,101],'device':['AMD',54,34,2**30,8*2**30,88]})
            merged=t.combine(cards,{'GPU-a':['NVIDIA',65,None,None,None,0]})
            self.assertEqual(len(merged),2)
            self.assertEqual(merged['GPU-a'],['NVIDIA',65,0,2**29,8*2**30,0])

    def test_ram(self):
        with patch.object(t,'optional',side_effect=['123','max']):
            self.assertEqual(t.memory('LXC'),[123,None])
        with patch.object(t,'optional',return_value='MemTotal: 1000 kB\nMemAvailable: 420 kB'):
            self.assertEqual(t.memory('HOST'),[580*1024,1000*1024])

if __name__=='__main__': unittest.main()
