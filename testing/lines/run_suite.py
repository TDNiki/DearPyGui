"""Run the Windows DPG-LINE-01 suite from a checkout or unpacked kit."""
import argparse
import ctypes
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import benchmark
from check_wheel import VERSION
import endurance
import suite_report

FLAGS = ["-E", "-s", "-B", "-X", "utf8", "-X", "faulthandler", "-u"]
PYVER = {"310":"3.10","313":"3.13"}


def locate(abi):
    configured = os.getenv("DPG_PY"+abi)
    candidates = [[configured]] if configured else [
        [sys.executable], [ROOT/f"build/lines/cp{abi}/tools/python.exe"],
        [Path(os.getenv("LOCALAPPDATA","."))/f"Programs/Python/Python{abi}/python.exe"],
        [shutil.which("python")], [shutil.which("py"), "-"+PYVER[abi]]]
    for cmd in candidates:
        if not cmd[0] or not Path(cmd[0]).is_file() or "WindowsApps" in str(cmd[0]):
            continue
        try:
            result = subprocess.check_output([*cmd,"-I","-X","utf8","-c",
                "import sys,struct,platform;print(sys.executable) if sys.version_info[:2]==(3,"+
                abi[1:]+") and struct.calcsize('P')==8 and platform.python_implementation()=='CPython' else sys.exit(1)"],
                text=True,encoding="utf-8",timeout=10,stderr=subprocess.DEVNULL)
            return Path(result.strip())
        except (OSError,subprocess.SubprocessError):
            continue
    return None


def host():
    import winreg
    info = {"ОС":platform.platform(), "Папка":str(ROOT)}
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
        info["Процессор"] = winreg.QueryValueEx(key,"ProcessorNameString")[0].strip()
    mem=(ctypes.c_ulonglong*8)()
    mem[0]=64
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
        info["ОЗУ"]=f"{mem[1]/2**30:.1f} ГиБ"
    user=ctypes.windll.user32
    user.SetProcessDPIAware()
    info["Экран"]=f"{user.GetSystemMetrics(0)} × {user.GetSystemMetrics(1)}"
    info["DPI"]=getattr(user,"GetDpiForSystem",lambda:0)()
    info["Сеанс"]="RDP" if user.GetSystemMetrics(0x1000) else "Локальный или виртуальный"
    try:
        gpus=subprocess.check_output(["nvidia-smi","--query-gpu=name,driver_version","--format=csv,noheader"],
                                     timeout=5,text=True,errors="replace",stderr=subprocess.DEVNULL)
        info["NVIDIA и драйвер"]=gpus.strip()
    except (OSError,subprocess.SubprocessError):
        pass
    try:
        keypath=r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,keypath) as key:
            for i in range(winreg.QueryInfoKey(key)[0]):
                name=winreg.EnumKey(key,i)
                if name.isdecimal():
                    try:
                        with winreg.OpenKey(key,name) as adapter:
                            info["Видео "+name]=" · ".join(winreg.QueryValueEx(adapter,k)[0]
                                for k in ("DriverDesc","DriverVersion"))
                    except OSError:
                        continue
    except OSError:
        pass
    try:
        power=subprocess.check_output(["powercfg","/getactivescheme"],timeout=5)
        try:
            info["План питания"]=power.decode("utf8").strip()
        except UnicodeDecodeError:
            info["План питания"]=power.decode("oem",errors="replace").strip()
    except (OSError,subprocess.SubprocessError):
        pass
    return info


def wheel(folder, abi, version):
    package="dpgs" if folder=="dpgs" else "dearpygui"
    p=ROOT/"dist"/folder/f"{package}-{version}-cp{abi}-cp{abi}-win_amd64.whl"
    checksum=hashlib.sha256(p.read_bytes()).hexdigest()
    if checksum != p.with_suffix(".whl.sha256").read_text("ascii").split()[0].lower():
        raise ValueError(f"SHA-256 не совпадает — {p.name}")
    with zipfile.ZipFile(p) as z:
        if z.testzip():
            raise ValueError("Повреждён wheel")
        module=hashlib.sha256(z.read(f"{package}/_dearpygui.pyd")).hexdigest()
    return p,checksum,module


def compiler():
    if shutil.which("cl.exe"):
        return []
    vswhere=Path(os.environ["ProgramFiles(x86)"])/"Microsoft Visual Studio/Installer/vswhere.exe"
    if vswhere.is_file():
        installations=subprocess.check_output([vswhere,"-products","*","-requires",
            "Microsoft.VisualStudio.Component.VC.Tools.x86.x64","-property","installationPath","-utf8"],
            timeout=10,encoding="utf-8").splitlines()
        for directory in sorted(installations,key=lambda d:"2022" not in d):
            vc=Path(directory)/"VC/Auxiliary/Build/vcvars64.bat"
            if vc.is_file():
                return [vc]
    return None


class Suite:
    def __init__(self,args):
        self.args=args
        self.mode="check" if args.check else "phase" if args.phase else "quick" if args.quick else "full"
        if args.retest:
            self.mode="retest-quick" if args.quick else "retest"
        self.runs=1 if args.quick else 5
        now=datetime.now().astimezone()
        self.out=ROOT/"local-docs/reports/lines/reports"/(now.strftime("%Y%m%d-%H%M%S-")+self.mode+"-"+str(os.getpid()))
        self.out.mkdir(parents=True)
        for sub in ("logs","images","bench"):
            (self.out/sub).mkdir()
        self.env=os.environ.copy()
        for name in list(self.env):
            if name.startswith(("PIP_", "PYTHON")) or name=="DPG_LINES_FAULT":
                del self.env[name]
        self.env.update(PIP_CONFIG_FILE=os.devnull,DPG_CAPTURE=str(self.out/"images"))
        self.data=dict(mode=self.mode,started=now.isoformat(timespec="seconds"),steps=[],samples=[],
                       expected=0 if args.check or args.phase else self.runs*(10 if args.retest else 12),host={},previous=[])
        self.modules={}
        self.work=self.out

    def checkpoint(self):
        suite_report.save(self.out,self.data)

    def note(self,title,state,detail):
        print(f"[{state}] {title} — {detail}",flush=True)
        self.data["steps"].append(dict(title=title,state=state,detail=detail))
        self.checkpoint()

    def step(self,title,cmd,timeout,inspect=None):
        rel=f"logs/{len(self.data['steps'])+1:03}.txt"
        row=dict(title=title,state="run",log=rel)
        self.data["steps"].append(row)
        print(f"[{len(self.data['steps']):02}] {title}",flush=True)
        self.checkpoint()
        start=time.monotonic()
        try:
            with (self.out/rel).open("wb") as stream:
                subprocess.run(cmd,cwd=self.work,env=self.env,stdout=stream,
                               stderr=subprocess.STDOUT,check=True,timeout=timeout)
            row["state"]="ok"
            if inspect:
                inspect(row)
        except (OSError,subprocess.SubprocessError,ValueError,KeyError,RuntimeError) as exc:
            row.update(state="fail",detail=str(exc))
        row["seconds"]=round(time.monotonic()-start,2)
        print("    "+suite_report.NAMES[row["state"]]+" "+row.get("detail",""),flush=True)
        self.checkpoint()
        return row["state"]=="ok"

    def geometry(self):
        vc=compiler()
        if vc is None:
            self.note("Геометрия C++","skip","Нет MSVC x64. Требуются C++ Build Tools.")
            return
        shutil.copytree(ROOT/"src/lines",self.work/"src/lines")
        (self.work/"testing/lines").mkdir(parents=True)
        shutil.copy2(HERE/"geometry_test.cpp",self.work/"testing/lines")
        cmd=["cl.exe","/nologo","/EHsc","/std:c++17","/Fe:geometry.exe","testing\\lines\\geometry_test.cpp"]
        if vc:
            script=self.work/"geometry.cmd"
            script.write_text('@echo off\ncall "%DPG_VCVARS%" >nul || exit /b 1\n'+" ".join(cmd)+"\n","ascii")
            self.env["DPG_VCVARS"]=str(vc[0])
            cmd=["cmd.exe","/d","/c","geometry.cmd"]
        if self.step("Сборка теста C++",cmd,120):
            self.step("Геометрия C++ · перенос фазы, блоки и DPI",[self.work/"geometry.exe"],30)

    def install(self,exe,label,package):
        dest=self.work/label
        if not self.step(f"Отдельная среда {label}",[exe,*FLAGS,"-m","venv","--without-pip",dest],90):
            return None
        py=dest/"Scripts/python.exe"
        if self.step(f"Офлайн-установка {label}",[exe,*FLAGS,"-m","pip","--python",py,
            "--disable-pip-version-check","--no-input","install","--no-index","--no-deps",
            "--no-cache-dir",package],120):
            return py
        return None

    def packages(self):
        envs={}
        for abi in PYVER:
            exe=locate(abi)
            label=f"CPython {PYVER[abi]} x64"
            if not exe:
                self.note(label,"skip",f"Не найден. Задайте DPG_PY{abi}.")
                continue
            self.data["host"][label]=str(exe)
            for original in (False,True) if abi=="310" and self.mode!="phase" else (False,):
                key="base" if original else abi
                try:
                    path,sha,self.modules[key]=wheel("baseline" if original else "dpgs",
                        abi,"2.3.1" if original else VERSION)
                except (ValueError,OSError,zipfile.BadZipFile) as exc:
                    self.note("Проверка wheel "+key,"fail",str(exc))
                    continue
                self.data["host"][path.name]=sha
                if self.mode=="phase":
                    envs[key]=self.install(exe,key,path)
                    return envs
                if not original:
                    for numpy in (False,True):
                        args=[]
                        variant="NumPy" if numpy else "списки"
                        if numpy:
                            name=f"numpy-2.2.6-cp{abi}-cp{abi}-win_amd64.whl"
                            dep=next((d/name for d in (ROOT/"build/lines/deps",ROOT/"deps")
                                      if (d/name).is_file()),None)
                            if not dep:
                                self.note(label+" · NumPy","skip","Отсутствует "+name)
                                continue
                            args+=["--numpy",dep]
                        if self.mode!="check":
                            args.append("--window")
                        result=self.out/f"wheel-{abi}-{'numpy' if numpy else 'plain'}.json"
                        self.step(f"Установка и API · {label} · {variant}",
                            [exe,*FLAGS,HERE/"check_wheel.py",path,"--output",result,*args],360)
                if abi=="310" or not envs.get("310"):
                    envs[key]=self.install(exe,key,path)
        return envs

    def paired_packages(self):
        envs={}
        exe=locate("310")
        if not exe:
            self.note("CPython 3.10 x64","fail","Не найден. Задайте DPG_PY310.")
            return envs
        self.data["host"]["CPython 3.10 x64"]=str(exe)
        for key,version in (("previous","2.3.1+lines.2"),("310",VERSION)):
            path,sha,self.modules[key]=wheel("lines" if key=="previous" else "dpgs","310",version)
            self.data["host"][path.name]=sha
            envs[key]=self.install(exe,key,path)
        return envs

    def measure(self,py,base=None,previous=None):
        seconds,warm=(3,1) if self.args.quick else (60,10)
        bench=self.out/"bench"
        profiles=("P1","P2") if previous else benchmark.SIZES
        modes=benchmark.MODES[1:] if previous else benchmark.MODES
        for run in range(self.runs):
            offset=run % len(modes)
            for profile in profiles:
                for mode in modes[offset:]+modes[:offset]:
                    jobs=[("base",base)] if mode=="A" else [("310",py)]
                    if previous and mode in ("dashed","mixed"):
                        jobs.append(("previous",previous))
                        if run%2==0:
                            jobs.reverse()
                    for key,exe in jobs:
                        dest=bench/"previous" if key=="previous" else bench
                        label=("lines.2" if key=="previous" else VERSION.split("+")[-1]) if previous else ""
                        self.measure_one(exe,key,dest,profile,mode,run+1,seconds,warm,label)
        if not previous:
            self.step("Сводка П1–П3",[sys.executable,*FLAGS,HERE/"summarize.py",bench],180)

    def measure_one(self,exe,key,dest,profile,mode,run,seconds,warm,label):
        def collect(row):
            path=dest/f"{profile}-{mode}-{run}.json"
            result=suite_report.inspect_sample(path,mode,profile,run,self.modules[key])
            result["name"]=path.relative_to(self.out/"bench").as_posix()
            self.data["previous" if key=="previous" else "samples"].append(result)
            row["detail"]=f"p95 {result['p95']:.3f} мс"
            if result["update_p95"] is not None:
                row["detail"]+=f" · с обновлением {result['update_p95']:.3f} мс"
            if result["issues"]:
                row["state"]="warn"
                row["detail"]+=" · "+" ".join(result["issues"])
        self.step(f"{profile} · {mode} {label} · {run}/{self.runs}",
            [exe,*FLAGS,HERE/"benchmark.py","--profile",profile,
             "--mode",mode,"--run",str(run),"--seconds",str(seconds),"--warmup",str(warm),
             "--fixed-window","--out",dest],seconds+warm+120,collect)

    def endurance(self,py):
        duration=10 if self.mode=="quick" else 3600
        def collect(row):
            m=endurance.summary(self.out/"memory.csv")
            m["trace"]=json.loads((self.out/"endurance-summary.json").read_bytes())
            m["worst"]=suite_report.longest_event(self.out/"endurance.jsonl",m["trace"])
            self.data["memory"]=m
            if m["trace"]["events"]:
                row.update(state="warn",detail=f"Событий в endurance.jsonl — {m['trace']['events']}")
            if m["seconds"]<duration or m["updates"]!=20*duration or m["occluded"]:
                row.update(state="warn",detail=f"Обновлений {m['updates']} из {20*duration}, "
                           f"невидимых кадров {m['occluded']}. См. memory.csv")
        self.step(f"И11 · наблюдение за памятью П2 · {duration} с",
                  [py,*FLAGS,HERE/"benchmark.py","--profile","P2","--mode","mixed",
                   "--endurance","--fixed-window","--run","1","--warmup","1" if self.mode=="quick" else "10",
                   "--seconds",str(duration),"--out",self.out],duration+240,collect)

    def execute(self):
        self.data["host"]=host()
        if self.mode!="check" and self.data["host"]["Сеанс"]=="RDP":
            self.note("Удалённый рабочий стол","warn","Для приёмки нужен локальный сеанс.")
        self.step("Самопроверка стенда без графики",[sys.executable,*FLAGS,HERE/"test_suite.py","-v"],60)
        self.step("Эталонная геометрия Python",[sys.executable,*FLAGS,"-m","unittest",
            "discover","-s",HERE,"-p","test_reference.py","-v"],60)
        try:
            self.geometry()
        except (OSError,subprocess.SubprocessError) as exc:
            self.note("Геометрия C++","fail",str(exc))
        envs=self.paired_packages() if self.args.retest else self.packages()
        py=envs.get("310") or envs.get("313")
        if not py:
            self.note("Тестовая среда","fail","Не удалось установить сборку со стилями.")
            return
        if self.mode=="phase":
            if self.data["host"]["DPI"]!=96:
                self.note("Фаза штрихов","skip","Проверка пикселей требует масштаба 100 %.")
                return
            self.step("Direct3D · фаза штрихов при прокрутке и масштабировании",
                      [py,*FLAGS,HERE/"test_renderer.py","-v",
                       "Renderer.test_phase_while_scrolling_float_limits",
                       "Renderer.test_scrolling_and_zoom"],90)
            return
        if self.args.retest:
            if not envs.get("previous"):
                self.note("Сравнение сборок","fail","Нет среды с lines.2.")
                return
            self.step("Контракт API dpgs",[py,*FLAGS,HERE/"test_api.py","-v"],90)
        tests=next((p for p in (ROOT/"source/testing",ROOT/"build/lines/baseline/testing",
                    ROOT/"testing") if (p/"simple_tests.py").exists()),None)
        if tests:
            # Exercise the installed fork without editing the upstream test file
            # or redirecting unrelated imports in the interpreter.
            stock = self.work / "stock-tests"
            stock.mkdir()
            source = (tests/"simple_tests.py").read_text(encoding="utf-8-sig")
            original = "import dearpygui.dearpygui as dpg"
            if source.count(original) != 1:
                raise ValueError("Unexpected import in upstream simple_tests.py")
            (stock/"simple_tests.py").write_text(
                source.replace(original, "import dpgs as dpg"), encoding="utf-8")
            self.step("Штатные тесты Dear PyGui",[py,*FLAGS,"-m","unittest","discover",
                      "-s",stock,"-p","simple_tests.py","-v"],90)
        else:
            self.note("Штатные тесты Dear PyGui","skip","Нет simple_tests.py")
        if self.mode=="check":
            return
        self.step("Демо, источники данных, тема, таблица и узлы",[py,*FLAGS,HERE/"regression.py"],120)
        selection=[]
        if self.data["host"]["DPI"]!=96:
            self.note("Сравнение пикселей","skip","Эталонные координаты рассчитаны на 100 % DPI.")
            selection=["Renderer.test_cache","Renderer.test_move_timer_diagnostics",
                       "Renderer.test_buffer_reuse_on_zoom_and_scroll"]
        self.step("Кеш Direct3D" if selection else "Direct3D · пиксели и кеш",
                  [py,*FLAGS,HERE/"test_renderer.py","-v",*selection],180)
        if self.args.retest:
            self.measure(py,previous=envs["previous"])
            return
        count=2 if self.mode=="quick" else 100
        self.step(f"Создание и удаление · {count} циклов",
                  [py,*FLAGS,HERE/"cycles.py","--cycles",str(count)],600)
        if envs.get("310") and envs.get("base"):
            self.measure(py,envs["base"])
        else:
            self.note("Сравнение П1–П3","skip","Нужны обе сборки для Python 3.10.")
        self.endurance(py)


def main():
    sys.stdout.reconfigure(errors="replace")
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--check",action="store_true",help="Offline checks without rendering")
    mode.add_argument("--phase",action="store_true",help="Geometry and scrolling phase tests with a viewport")
    mode.add_argument("--quick",action="store_true",help="Short smoke test with real windows")
    parser.add_argument("--retest",action="store_true",help="Compare lines.2 and dpgs in P1 and P2")
    parser.add_argument("--no-open",action="store_true",help="Do not launch the report in a browser")
    args=parser.parse_args()
    if args.retest and (args.phase or args.check):
        parser.error("--retest supports --quick and --no-open")
    suite=Suite(args)
    report=suite.out/"report.html"
    print("DPG-LINE-01 ·",suite.mode,"\n",report,flush=True)
    awake=False
    try:
        suite.checkpoint()
        if not args.check:
            print("Оставьте рабочий стол открытым, не сворачивайте и не закрывайте окна тестов.\n"
                  "Для сравнения нужны 1920 × 1080 и масштаб 100 %.",flush=True)
            if suite.mode=="full":
                print("Полный прогон занимает около 2 ч 15–30 мин.",flush=True)
            elif suite.mode=="retest":
                print("Сравнение lines.2 и dpgs занимает около часа.",flush=True)
            awake=ctypes.windll.kernel32.SetThreadExecutionState(0x80000003)
        with tempfile.TemporaryDirectory(prefix="dpg-suite-",ignore_cleanup_errors=True) as temp:
            suite.work=Path(temp)
            suite.execute()
    except KeyboardInterrupt:
        for step in suite.data["steps"]:
            if step["state"]=="run":
                step.update(state="fail",detail="Прервано пользователем")
        suite.note("Остановка","fail","Получено Ctrl+C.")
    except Exception as exc:
        (suite.out/"fatal.txt").write_text(traceback.format_exc(),encoding="utf-8")
        suite.note("Ошибка запуска","fail",str(exc))
        suite.data["steps"][-1]["log"]="fatal.txt"
    finally:
        if awake:
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        rc=suite_report.save(suite.out,suite.data,final=True)
        print("Итог:",suite_report.NAMES[suite.data["status"]],"\n",report,flush=True)
        if not args.no_open:
            try:
                os.startfile(str(report))
            except OSError as exc:
                print("Откройте отчёт вручную.",exc)
    return rc


if __name__=="__main__":
    sys.exit(main())
