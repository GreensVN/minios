#!/usr/bin/env python3
"""
MiniOS Enhanced System Monitor and Shell v4.4
Công cụ giám sát và quản lý hệ thống nâng cao cho MiniOS
"""

import io
import os
import sys
import time
import shlex
import random
import threading
from contextlib import redirect_stdout
from datetime import datetime
from collections import deque

try:
    import readline
except ImportError:
    readline = None

# ========== ANSI Colors ==========
class Colors:
    RESET = '\033[0m'
    BOLD = '\033[1m'
    
    BLACK = '\033[30m'
    RED = '\033[31m'
    GREEN = '\033[32m'
    YELLOW = '\033[33m'
    BLUE = '\033[34m'
    MAGENTA = '\033[35m'
    CYAN = '\033[36m'
    WHITE = '\033[37m'
    
    BG_BLACK = '\033[40m'
    BG_RED = '\033[41m'
    BG_GREEN = '\033[42m'
    BG_YELLOW = '\033[43m'
    BG_BLUE = '\033[44m'

# ========== System Monitor ==========
class SystemMonitor:
    """Giám sát các thông số hệ thống"""
    
    def __init__(self):
        self.start_time = time.time()
        self.cpu_history = deque(maxlen=60)
        self.memory_history = deque(maxlen=60)
        self.disk_history = deque(maxlen=60)
        self.network_rx = 0
        self.network_tx = 0
        self.process_count = 0
        self.running = False
        self.monitor_thread = None
        
    def start_monitoring(self):
        """Bật monitoring thread"""
        self.running = True
        self.monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self.monitor_thread.start()
    
    def stop_monitoring(self):
        """Tắt monitoring thread"""
        self.running = False
        if self.monitor_thread:
            self.monitor_thread.join(timeout=1)
    
    def _monitor_loop(self):
        """Background monitoring loop"""
        while self.running:
            self.cpu_history.append(self.get_cpu_usage())
            self.memory_history.append(self.get_memory_info()['percent'])
            self.disk_history.append(self.get_disk_info()['percent'])
            time.sleep(1)
    
    def get_uptime(self):
        """Lấy thời gian hoạt động"""
        uptime = time.time() - self.start_time
        days = int(uptime // 86400)
        hours = int((uptime % 86400) // 3600)
        minutes = int((uptime % 3600) // 60)
        seconds = int(uptime % 60)
        
        if days > 0:
            return f"{days}d {hours:02d}:{minutes:02d}:{seconds:02d}"
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    
    def get_cpu_usage(self):
        """Giả lập CPU usage"""
        return random.randint(10, 85)
    
    def get_memory_info(self):
        """Giả lập memory info"""
        total = 256 * 1024 * 1024  # 256 MB
        used = random.randint(50000000, 150000000)
        free = total - used
        percent = (used / total) * 100
        return {
            'total': total,
            'used': used,
            'free': free,
            'percent': percent
        }
    
    def get_disk_info(self):
        """Giả lập disk info"""
        total = 10 * 1024 * 1024 * 1024  # 10 GB
        used = random.randint(2000000000, 8000000000)
        free = total - used
        percent = (used / total) * 100
        return {
            'total': total,
            'used': used,
            'free': free,
            'percent': percent
        }
    
    def get_network_stats(self):
        """Giả lập network statistics"""
        self.network_rx += random.randint(100, 1000)
        self.network_tx += random.randint(50, 500)
        return {
            'rx': self.network_rx,
            'tx': self.network_tx
        }
    
    def get_cpu_temperature(self):
        """Giả lập CPU temperature"""
        return random.randint(35, 70)
    
    def draw_bar(self, percent, width=50, char='█'):
        """Vẽ thanh progress bar"""
        filled = int(width * percent / 100)
        empty = width - filled
        
        if percent < 50:
            color = Colors.GREEN
        elif percent < 75:
            color = Colors.YELLOW
        else:
            color = Colors.RED
        
        return f"{color}{char * filled}{Colors.RESET}{'░' * empty}"
    
    def display_dashboard(self):
        """Hiển thị dashboard giám sát"""
        print("\033[2J\033[H", end='')  # Clear screen
        
        # Header
        print(Colors.CYAN + Colors.BOLD)
        print("╔" + "═" * 78 + "╗")
        print("║" + " " * 25 + "MiniOS System Monitor v4.4" + " " * 27 + "║")
        print("╚" + "═" * 78 + "╝")
        print(Colors.RESET)
        
        # Time and Uptime
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        uptime = self.get_uptime()
        print(f"\n{Colors.BOLD}Time:{Colors.RESET} {now}")
        print(f"{Colors.BOLD}Uptime:{Colors.RESET} {uptime}")
        
        # CPU
        cpu = self.get_cpu_usage()
        temp = self.get_cpu_temperature()
        print(f"\n{Colors.BOLD}CPU Usage:{Colors.RESET} {cpu}% (Temp: {temp}°C)")
        print(self.draw_bar(cpu))
        
        # CPU History
        if len(self.cpu_history) > 0:
            print(f"{Colors.BOLD}CPU History (60s):{Colors.RESET}")
            self._draw_sparkline(list(self.cpu_history))
        
        # Memory
        mem = self.get_memory_info()
        print(f"\n{Colors.BOLD}Memory:{Colors.RESET} {mem['used']//1024//1024} MB / {mem['total']//1024//1024} MB ({mem['percent']:.1f}%)")
        print(self.draw_bar(mem['percent']))
        
        # Disk
        disk = self.get_disk_info()
        print(f"\n{Colors.BOLD}Disk:{Colors.RESET} {disk['used']//1024//1024//1024} GB / {disk['total']//1024//1024//1024} GB ({disk['percent']:.1f}%)")
        print(self.draw_bar(disk['percent']))
        
        # Network
        net = self.get_network_stats()
        print(f"\n{Colors.BOLD}Network:{Colors.RESET}")
        print(f"  RX: {net['rx']//1024} KB")
        print(f"  TX: {net['tx']//1024} KB")
        
        # Footer
        print(f"\n{Colors.YELLOW}Press Ctrl+C to return to shell{Colors.RESET}")
        print("─" * 80)
    
    def _draw_sparkline(self, data):
        """Vẽ sparkline chart"""
        if not data:
            return
        
        chars = ['▁', '▂', '▃', '▄', '▅', '▆', '▇', '█']
        max_val = max(data) if max(data) > 0 else 1
        
        line = ""
        for val in data:
            idx = int((val / max_val) * (len(chars) - 1))
            line += chars[idx]
        
        print(line)

# ========== Process Manager ==========
class ProcessManager:
    """Quản lý processes"""
    
    def __init__(self):
        self.processes = {}
        self.next_pid = 1
        
    def create_process(self, name, priority=5, user="root"):
        """Tạo process mới"""
        pid = self.next_pid
        self.processes[pid] = {
            'pid': pid,
            'name': name,
            'priority': priority,
            'state': 'running',
            'start_time': time.time(),
            'cpu_time': random.uniform(0, 100),
            'memory': random.randint(1024, 10240),
            'user': user,
            'threads': 1
        }
        self.next_pid += 1
        return pid
    
    def kill_process(self, pid):
        """Kill process"""
        if pid in self.processes:
            self.processes[pid]['state'] = 'terminated'
            del self.processes[pid]
            return True
        return False
    
    def suspend_process(self, pid):
        """Suspend process"""
        if pid in self.processes:
            self.processes[pid]['state'] = 'suspended'
            return True
        return False
    
    def resume_process(self, pid):
        """Resume process"""
        if pid in self.processes:
            self.processes[pid]['state'] = 'running'
            return True
        return False
    
    def list_processes(self, sort_by='pid'):
        """Liệt kê processes"""
        procs = sorted(self.processes.values(), key=lambda x: x[sort_by])
        
        print(f"\n{Colors.BOLD}PID   NAME                 USER     STATE      PRI  MEMORY   CPU_TIME  THREADS{Colors.RESET}")
        print("─" * 85)
        
        for proc in procs:
            state_color = Colors.GREEN if proc['state'] == 'running' else Colors.YELLOW
            print(f"{proc['pid']:<5} {proc['name']:<20} {proc['user']:<8} "
                  f"{state_color}{proc['state']:<10}{Colors.RESET} "
                  f"{proc['priority']:<4} {proc['memory']:<8} "
                  f"{proc['cpu_time']:<9.2f} {proc['threads']}")
    
    def get_process_count(self):
        """Lấy số lượng processes"""
        return len(self.processes)
    
    def get_process_info(self, pid):
        """Lấy thông tin process"""
        return self.processes.get(pid)

# ========== Filesystem Manager ==========
class FilesystemManager:
    """Quản lý filesystem ảo"""
    
    def __init__(self):
        self.root = {
            'type': 'dir',
            'children': {
                'bin': {'type': 'dir', 'children': {}},
                'etc': {'type': 'dir', 'children': {
                    'config.sys': {'type': 'file', 'size': 256, 'content': 'KERNEL_MODE=protected\n'}
                }},
                'home': {'type': 'dir', 'children': {}},
                'usr': {'type': 'dir', 'children': {}},
                'var': {'type': 'dir', 'children': {}},
                'tmp': {'type': 'dir', 'children': {}},
                'dev': {'type': 'dir', 'children': {}},
                'README.md': {
                    'type': 'file',
                    'size': 96,
                    'content': '# MiniOS v4.4 Shell\nWelcome to TreeOS / MiniOS v4.4!\nType help or tutorial to get started.\n'
                },
            }
        }
        self.current_path = '/'
    
    def get_node(self, path):
        """Lấy node tại path"""
        if path == '/':
            return self.root
        
        parts = path.strip('/').split('/')
        node = self.root
        
        for part in parts:
            if 'children' in node and part in node['children']:
                node = node['children'][part]
            else:
                return None
        
        return node
    
    def resolve(self, path):
        """Chuẩn hoá path (tương đối / tuyệt đối, '.' và '..')"""
        if not path:
            return self.current_path
        base = [] if path.startswith('/') else [p for p in self.current_path.split('/') if p]
        for part in path.split('/'):
            if part in ('', '.'):
                continue
            if part == '..':
                if base:
                    base.pop()
            else:
                base.append(part)
        return '/' + '/'.join(base)
    
    def cd(self, path):
        """Đổi thư mục hiện tại"""
        target = self.resolve(path)
        node = self.get_node(target)
        if node and node['type'] == 'dir':
            self.current_path = target
            return True
        return False
    
    def tree(self, path=None, prefix=''):
        """Trả về các dòng cây thư mục"""
        node = self.get_node(self.resolve(path))
        if not node or node['type'] != 'dir':
            return []
        lines = []
        items = sorted(node['children'].items())
        for i, (name, child) in enumerate(items):
            last = i == len(items) - 1
            lines.append(f"{prefix}{'└── ' if last else '├── '}{name}{'/' if child['type'] == 'dir' else ''}")
            if child['type'] == 'dir':
                lines.extend(self._tree_node(child, prefix + ('    ' if last else '│   ')))
        return lines
    
    def _tree_node(self, node, prefix):
        lines = []
        items = sorted(node['children'].items())
        for i, (name, child) in enumerate(items):
            last = i == len(items) - 1
            lines.append(f"{prefix}{'└── ' if last else '├── '}{name}{'/' if child['type'] == 'dir' else ''}")
            if child['type'] == 'dir':
                lines.extend(self._tree_node(child, prefix + ('    ' if last else '│   ')))
        return lines
    
    def ls(self, path=None):
        """List directory"""
        path = self.resolve(path)
        
        node = self.get_node(path)
        if not node or node['type'] != 'dir':
            return []
        
        entries = []
        for name, child in node['children'].items():
            icon = '📁' if child['type'] == 'dir' else '📄'
            size = child.get('size', 0) if child['type'] == 'file' else '-'
            entries.append((icon, name, size))
        
        return entries
    
    def mkdir(self, name, path=None, parents=False):
        """Create directory (supports relative/absolute paths and parents=True)"""
        if not name:
            return False
        raw = name if path is None else f"{path.rstrip('/')}/{name}"
        target = self.resolve(raw)
        if target == '/':
            return False
        if parents:
            cur = self.root
            for part in target.strip('/').split('/'):
                if part not in cur['children']:
                    cur['children'][part] = {'type': 'dir', 'children': {}}
                elif cur['children'][part]['type'] != 'dir':
                    return False
                cur = cur['children'][part]
            return True
        parent_path, _, leaf = target.rpartition('/')
        parent = self.get_node(parent_path or '/')
        if parent and parent['type'] == 'dir' and leaf and leaf not in parent['children']:
            parent['children'][leaf] = {'type': 'dir', 'children': {}}
            return True
        return False
    
    def touch(self, name, path=None):
        """Create file (supports relative/absolute paths)"""
        if not name:
            return False
        raw = name if path is None else f"{path.rstrip('/')}/{name}"
        target = self.resolve(raw)
        if target == '/':
            return False
        parent_path, _, leaf = target.rpartition('/')
        parent = self.get_node(parent_path or '/')
        if parent and parent['type'] == 'dir' and leaf:
            if leaf not in parent['children']:
                parent['children'][leaf] = {'type': 'file', 'size': 0, 'content': ''}
            elif parent['children'][leaf]['type'] != 'file':
                return False
            return True
        return False

    def read_file(self, path):
        """Read file content"""
        node = self.get_node(self.resolve(path))
        if node and node['type'] == 'file':
            return node.get('content', '')
        return None

    def write_file(self, path, content):
        """Write content to file (create if missing)"""
        target = self.resolve(path)
        if target == '/':
            return False
        parent_path, _, name = target.rpartition('/')
        parent = self.get_node(parent_path or '/')
        if not parent or parent['type'] != 'dir' or not name:
            return False
        existing = parent['children'].get(name)
        if existing and existing['type'] == 'dir':
            return False
        parent['children'][name] = {'type': 'file', 'size': len(content.encode('utf-8')), 'content': content}
        return True

    def rm(self, path, recursive=False):
        """Remove file or empty directory (or recursive if requested)"""
        target = self.resolve(path)
        if target == '/':
            return False, "cannot remove root '/'"
        parent_path, _, name = target.rpartition('/')
        parent = self.get_node(parent_path or '/')
        if not parent or name not in parent['children']:
            return False, f"no such file or directory: {path}"
        node = parent['children'][name]
        if node['type'] == 'dir' and node['children'] and not recursive:
            return False, f"directory not empty (use rm -r {path})"
        del parent['children'][name]
        if self.current_path == target or self.current_path.startswith(target + '/'):
            self.current_path = parent_path or '/'
        return True, None

    def copy(self, src_path, dst_path):
        """Copy file or directory"""
        import copy as _copy
        src_full = self.resolve(src_path)
        src_node = self.get_node(src_full)
        if not src_node:
            return False, f"no such file or directory: {src_path}"
        dst_full = self.resolve(dst_path)
        dst_node = self.get_node(dst_full)
        if dst_node and dst_node['type'] == 'dir':
            leaf = src_full.rsplit('/', 1)[-1]
            if not leaf:
                return False, "cannot copy root directory"
            dst_node['children'][leaf] = _copy.deepcopy(src_node)
            return True, None
        parent_path, _, leaf = dst_full.rpartition('/')
        parent = self.get_node(parent_path or '/')
        if not parent or parent['type'] != 'dir' or not leaf:
            return False, f"cannot copy to: {dst_path}"
        parent['children'][leaf] = _copy.deepcopy(src_node)
        return True, None

    def move(self, src_path, dst_path):
        """Move or rename file/directory"""
        src_full = self.resolve(src_path)
        if src_full == '/':
            return False, "cannot move root '/'"
        dst_full = self.resolve(dst_path)
        if dst_full == src_full or dst_full.startswith(src_full + '/'):
            return False, f"cannot move '{src_path}' into itself"
        ok, err = self.copy(src_path, dst_path)
        if not ok:
            return False, err
        return self.rm(src_path, recursive=True)

    def find(self, pattern, start_path=None):
        """Find files/dirs matching substring pattern"""
        base = self.resolve(start_path)
        node = self.get_node(base)
        if not node or node['type'] != 'dir':
            return []
        matches = []
        def walk(cur, cur_path):
            for name, child in sorted(cur['children'].items()):
                full = f"{cur_path.rstrip('/')}/{name}"
                if pattern.lower() in name.lower():
                    matches.append((full, child['type']))
                if child['type'] == 'dir':
                    walk(child, full)
        walk(node, base)
        return matches

# ========== MiniOS Shell ==========
class MiniOSShell:
    """Enhanced shell với nhiều tính năng"""
    
    def __init__(self):
        self.monitor = SystemMonitor()
        self.process_manager = ProcessManager()
        self.fs_manager = FilesystemManager()
        self.running = True
        self.command_history = []
        self.aliases = {
            'll': 'ls -l',
            'la': 'ls -a',
            'cls': 'clear'
        }
        self.env = {
            'USER': 'root',
            'HOME': '/home',
            'SHELL': '/bin/minios_shell',
            'OS': 'MiniOS v4.4.0',
            'PATH': '/bin:/usr/bin',
        }
        
        # Khởi tạo processes mẫu
        self.process_manager.create_process("kernel_idle", 0, "root")
        self.process_manager.create_process("system_monitor", 10, "root")
        self.process_manager.create_process("shell", 5, "user")
        self.process_manager.create_process("network_daemon", 7, "root")
        
        self.history_file = os.path.expanduser("~/.minios_shell_history")
        if readline is not None:
            try:
                if os.path.exists(self.history_file):
                    readline.read_history_file(self.history_file)
                readline.set_history_length(500)
            except OSError:
                pass
        self.monitor.start_monitoring()
    
    def print_banner(self):
        """In banner khởi động"""
        banner = f"""
{Colors.CYAN}{Colors.BOLD}
╔════════════════════════════════════════════════════════════════════════════╗
║                                                                            ║
║     ███╗   ███╗██╗███╗   ██╗██╗     ██████╗ ███████╗                     ║
║     ████╗ ████║██║████╗  ██║██║    ██╔═══██╗██╔════╝                     ║
║     ██╔████╔██║██║██╔██╗ ██║██║    ██║   ██║███████╗                     ║
║     ██║╚██╔╝██║██║██║╚██╗██║██║    ██║   ██║╚════██║                     ║
║     ██║ ╚═╝ ██║██║██║ ╚████║██║    ╚██████╔╝███████║                     ║
║     ╚═╝     ╚═╝╚═╝╚═╝  ╚═══╝╚═╝     ╚═════╝ ╚══════╝                     ║
║                                                                            ║
║                  Enhanced Shell v4.4 - All Systems Online                 ║
║                                                                            ║
╚════════════════════════════════════════════════════════════════════════════╝
{Colors.RESET}

{Colors.GREEN}Welcome to MiniOS Enhanced Shell!{Colors.RESET}
Type {Colors.YELLOW}'help'{Colors.RESET} for available commands or {Colors.YELLOW}'tutorial'{Colors.RESET} for a quick guide.
"""
        print(banner)
    
    def cmd_help(self, args):
        """Hiển thị help"""
        commands = {
            'System Information': [
                ('help', 'Show this help message'),
                ('about', 'About MiniOS'),
                ('info', 'Show system information'),
                ('uptime', 'Show system uptime'),
                ('date', 'Show current date and time'),
                ('uname', 'Print system information'),
            ],
            'Process Management': [
                ('ps', 'List all processes'),
                ('top', 'Display processes (sorted by CPU)'),
                ('kill <pid>', 'Kill a process'),
                ('suspend <pid>', 'Suspend a process'),
                ('resume <pid>', 'Resume a process'),
                ('start <name> [pri]', 'Start a new process'),
            ],
            'System Monitor': [
                ('monitor', 'Start system monitor dashboard'),
                ('meminfo', 'Show memory information'),
                ('diskinfo', 'Show disk information'),
                ('netstat', 'Show network statistics'),
                ('cpu', 'Show CPU information'),
            ],
            'Filesystem': [
                ('ls [path]', 'List directory contents'),
                ('pwd', 'Print working directory'),
                ('cd <dir>', 'Change directory'),
                ('mkdir <name>', 'Create directory'),
                ('touch <name>', 'Create file'),
                ('cat <file>', 'Display file contents'),
                ('write <file> <txt>', 'Write text to a file'),
                ('rm [-r] <path>', 'Remove file or directory'),
                ('find <name>', 'Search files and directories'),
                ('tree', 'Show directory tree'),
            ],
            'Utilities': [
                ('tutorial', 'Show quick-start tutorial'),
                ('calc <expr>', 'Evaluate safe math expression'),
                ('env [K=V]', 'Show or set environment variables'),
                ('clear', 'Clear screen'),
                ('history', 'Show command history'),
                ('alias', 'Show/set aliases'),
                ('echo <text>', 'Print text'),
                ('sleep <sec>', 'Sleep for seconds'),
            ],
            'System Control': [
                ('reboot', 'Reboot system'),
                ('shutdown', 'Shutdown system'),
                ('exit', 'Exit shell'),
            ]
        }
        
        print()
        for category, cmds in commands.items():
            print(f"{Colors.CYAN}{Colors.BOLD}{category}:{Colors.RESET}")
            for cmd, desc in cmds:
                print(f"  {Colors.GREEN}{cmd:<20}{Colors.RESET} - {desc}")
            print()
    
    def cmd_monitor(self, args):
        """Bật system monitor"""
        print(f"{Colors.YELLOW}Starting system monitor... (Press Ctrl+C to stop){Colors.RESET}")
        try:
            while True:
                self.monitor.display_dashboard()
                time.sleep(1)
        except KeyboardInterrupt:
            print(f"\n\n{Colors.GREEN}Monitor stopped.{Colors.RESET}\n")
    
    def cmd_ps(self, args):
        """List processes"""
        sort_by = args[0] if args else 'pid'
        if sort_by not in ['pid', 'cpu_time', 'memory', 'name']:
            sort_by = 'pid'
        self.process_manager.list_processes(sort_by)
        print()
    
    def cmd_top(self, args):
        """Show top processes"""
        self.process_manager.list_processes('cpu_time')
        print()
    
    def cmd_info(self, args):
        """Hiển thị system info"""
        mem = self.monitor.get_memory_info()
        disk = self.monitor.get_disk_info()
        
        print(f"\n{Colors.CYAN}{Colors.BOLD}╔═══════════════════════════════════════════════════════════╗")
        print("║           MiniOS System Information v4.4                  ║")
        print(f"╚═══════════════════════════════════════════════════════════╝{Colors.RESET}")
        print(f"\n{Colors.BOLD}OS:{Colors.RESET}           MiniOS v4.4.0 Enhanced")
        print(f"{Colors.BOLD}Architecture:{Colors.RESET} x86 (32-bit)")
        print(f"{Colors.BOLD}Kernel:{Colors.RESET}       4.4.0-enhanced")
        print(f"{Colors.BOLD}Build Date:{Colors.RESET}   {datetime.now().strftime('%Y-%m-%d')}")
        print(f"{Colors.BOLD}Uptime:{Colors.RESET}       {self.monitor.get_uptime()}")
        print(f"{Colors.BOLD}Processes:{Colors.RESET}    {self.process_manager.get_process_count()}")
        print(f"{Colors.BOLD}Memory:{Colors.RESET}       {mem['used']//1024//1024} MB / {mem['total']//1024//1024} MB")
        print(f"{Colors.BOLD}Disk:{Colors.RESET}         {disk['used']//1024//1024//1024} GB / {disk['total']//1024//1024//1024} GB")
        print()
    
    def cmd_ls(self, args):
        """List directory"""
        paths = [a for a in args if not a.startswith('-')]
        path = paths[0] if paths else None
        if self.fs_manager.get_node(self.fs_manager.resolve(path)) is None:
            print(f"{Colors.RED}ls: no such directory: {path}{Colors.RESET}")
            return
        entries = self.fs_manager.ls(path)
        if not entries:
            print("(empty)")
            return
        
        print()
        for icon, name, size in entries:
            size_str = f"{size:>8}" if isinstance(size, int) else f"{size:>8}"
            print(f"{icon}  {name:<30} {size_str}")
        print()
    
    def cmd_about(self, args):
        """About"""
        print(f"\n{Colors.CYAN}{Colors.BOLD}MiniOS Shell v4.4{Colors.RESET} - host-side simulator of the MiniOS command shell.")
        print("The real kernel lives in Kernel.c; build it with 'make' and run 'make run'.\n")
    
    def cmd_date(self, args):
        """Ngày giờ hiện tại"""
        print(datetime.now().strftime('%a %b %d %H:%M:%S %Y'))
    
    def cmd_uname(self, args):
        """uname"""
        print("MiniOS 4.4.0 i686 MiniOS-Shell" if args and args[0] == '-a' else "MiniOS")
    
    def cmd_kill(self, args):
        """Kill process"""
        if not args or not args[0].isdigit():
            print(f"{Colors.RED}Usage: kill <pid>{Colors.RESET}")
            return
        pid = int(args[0])
        if pid == 1:
            print(f"{Colors.RED}Cannot kill kernel_idle (pid 1){Colors.RESET}")
        elif self.process_manager.kill_process(pid):
            print(f"Process {pid} terminated")
        else:
            print(f"{Colors.RED}No such process: {pid}{Colors.RESET}")
    
    def cmd_suspend(self, args):
        """Suspend process"""
        if not args or not args[0].isdigit() or not self.process_manager.suspend_process(int(args[0])):
            print(f"{Colors.RED}Usage: suspend <pid>{Colors.RESET}")
        else:
            print(f"Process {args[0]} suspended")
    
    def cmd_resume(self, args):
        """Resume process"""
        if not args or not args[0].isdigit() or not self.process_manager.resume_process(int(args[0])):
            print(f"{Colors.RED}Usage: resume <pid>{Colors.RESET}")
        else:
            print(f"Process {args[0]} resumed")
    
    def cmd_start(self, args):
        """Start process"""
        if not args:
            print(f"{Colors.RED}Usage: start <name> [priority]{Colors.RESET}")
            return
        pri = int(args[1]) if len(args) > 1 and args[1].isdigit() else 5
        pid = self.process_manager.create_process(args[0], pri, "user")
        print(f"Started '{args[0]}' with pid {pid}")
    
    def cmd_meminfo(self, args):
        """Memory info"""
        mem = self.monitor.get_memory_info()
        print(f"\nMemTotal: {mem['total']//1024:>10} kB\nMemUsed:  {mem['used']//1024:>10} kB\n"
              f"MemFree:  {mem['free']//1024:>10} kB\nUsage:    {mem['percent']:>9.1f} %\n")
    
    def cmd_diskinfo(self, args):
        """Disk info"""
        disk = self.monitor.get_disk_info()
        gb = 1024 ** 3
        print(f"\nFilesystem   Size   Used  Avail  Use%\n/dev/hda  {disk['total']/gb:5.1f}G {disk['used']/gb:5.1f}G "
              f"{disk['free']/gb:5.1f}G {disk['percent']:4.0f}%\n")
    
    def cmd_netstat(self, args):
        """Network stats"""
        net = self.monitor.get_network_stats()
        print(f"\neth0  RX bytes: {net['rx']:>12}  TX bytes: {net['tx']:>12}\n")
    
    def cmd_cpu(self, args):
        """CPU info"""
        print(f"\nCPU usage: {self.monitor.get_cpu_usage()}%   temperature: {self.monitor.get_cpu_temperature()}°C\n")
    
    def cmd_pwd(self, args):
        """Print working directory"""
        print(self.fs_manager.current_path)
    
    def cmd_cd(self, args):
        """Change directory"""
        target = args[0] if args else '/'
        if not self.fs_manager.cd(target):
            print(f"{Colors.RED}cd: no such directory: {target}{Colors.RESET}")
    
    def cmd_mkdir(self, args):
        """Create directory (supports -p)"""
        parents = '-p' in args
        targets = [a for a in args if a != '-p']
        if not targets:
            print(f"{Colors.RED}Usage: mkdir [-p] <dir>{Colors.RESET}")
            return
        for t in targets:
            if not self.fs_manager.mkdir(t, parents=parents):
                print(f"{Colors.RED}mkdir: cannot create directory '{t}'{Colors.RESET}")
    
    def cmd_touch(self, args):
        """Create file"""
        if not args:
            print(f"{Colors.RED}Usage: touch <file>{Colors.RESET}")
            return
        for t in args:
            if not self.fs_manager.touch(t):
                print(f"{Colors.RED}touch: cannot create file '{t}'{Colors.RESET}")
    
    def cmd_tutorial(self, args):
        """Quick-start tutorial"""
        print(f"\n{Colors.CYAN}{Colors.BOLD}=== MiniOS Shell Quick-Start Tutorial ==={Colors.RESET}")
        print(f"  1. {Colors.GREEN}Explore files:{Colors.RESET}  ls, cd /etc, cat config.sys, tree")
        print(f"  2. {Colors.GREEN}Create & edit:{Colors.RESET}  mkdir /home/demo, write /home/demo/hi.txt Hello MiniOS, cat /home/demo/hi.txt")
        print(f"  3. {Colors.GREEN}Processes:{Colors.RESET}      ps, top, start worker 4, suspend 5, resume 5, kill 5")
        print(f"  4. {Colors.GREEN}System stats:{Colors.RESET}   info, meminfo, diskinfo, cpu, netstat, uptime")
        print(f"  5. {Colors.GREEN}Utilities:{Colors.RESET}      calc (2+3)*4, env, alias, history\n")

    def cmd_cat(self, args):
        """Display file contents"""
        if not args:
            print(f"{Colors.RED}Usage: cat <file>{Colors.RESET}")
            return
        content = self.fs_manager.read_file(args[0])
        if content is None:
            print(f"{Colors.RED}cat: no such file: {args[0]}{Colors.RESET}")
            return
        print(content, end='' if content.endswith('\n') else '\n')

    def cmd_write(self, args):
        """Write text to a file"""
        if len(args) < 2:
            print(f"{Colors.RED}Usage: write <file> <text>{Colors.RESET}")
            return
        path, text = args[0], ' '.join(args[1:]) + '\n'
        if not self.fs_manager.write_file(path, text):
            print(f"{Colors.RED}write: cannot write to {path}{Colors.RESET}")
        else:
            print(f"Wrote {len(text)} bytes to {self.fs_manager.resolve(path)}")

    def cmd_rm(self, args):
        """Remove file or directory"""
        recursive = False
        targets = []
        for a in args:
            if a in ('-r', '-rf', '-fr'):
                recursive = True
            else:
                targets.append(a)
        if not targets:
            print(f"{Colors.RED}Usage: rm [-r] <path>{Colors.RESET}")
            return
        for t in targets:
            ok, err = self.fs_manager.rm(t, recursive=recursive)
            if not ok:
                print(f"{Colors.RED}rm: {err}{Colors.RESET}")

    def cmd_cp(self, args):
        """Copy file or directory"""
        if len(args) < 2:
            print(f"{Colors.RED}Usage: cp <src> <dst>{Colors.RESET}")
            return
        ok, err = self.fs_manager.copy(args[0], args[1])
        if not ok:
            print(f"{Colors.RED}cp: {err}{Colors.RESET}")

    def cmd_mv(self, args):
        """Move or rename file/directory"""
        if len(args) < 2:
            print(f"{Colors.RED}Usage: mv <src> <dst>{Colors.RESET}")
            return
        ok, err = self.fs_manager.move(args[0], args[1])
        if not ok:
            print(f"{Colors.RED}mv: {err}{Colors.RESET}")

    def cmd_grep(self, args):
        """Search lines matching pattern in a file"""
        if len(args) < 2:
            print(f"{Colors.RED}Usage: grep <pattern> <file>{Colors.RESET}")
            return
        pattern, path = args[0], args[1]
        content = self.fs_manager.read_file(path)
        if content is None:
            print(f"{Colors.RED}grep: no such file: {path}{Colors.RESET}")
            return
        for idx, line in enumerate(content.splitlines(), 1):
            if pattern.lower() in line.lower():
                print(f"{Colors.CYAN}{idx}:{Colors.RESET} {line}")

    def cmd_head(self, args):
        """Show first N lines of a file"""
        n, target = 10, None
        i = 0
        while i < len(args):
            if args[i] == '-n' and i + 1 < len(args):
                n = max(0, int(args[i + 1]))
                i += 2
            else:
                target = args[i]
                i += 1
        if not target:
            print(f"{Colors.RED}Usage: head [-n N] <file>{Colors.RESET}")
            return
        content = self.fs_manager.read_file(target)
        if content is None:
            print(f"{Colors.RED}head: no such file: {target}{Colors.RESET}")
            return
        for line in content.splitlines()[:n]:
            print(line)

    def cmd_tail(self, args):
        """Show last N lines of a file"""
        n, target = 10, None
        i = 0
        while i < len(args):
            if args[i] == '-n' and i + 1 < len(args):
                n = max(0, int(args[i + 1]))
                i += 2
            else:
                target = args[i]
                i += 1
        if not target:
            print(f"{Colors.RED}Usage: tail [-n N] <file>{Colors.RESET}")
            return
        content = self.fs_manager.read_file(target)
        if content is None:
            print(f"{Colors.RED}tail: no such file: {target}{Colors.RESET}")
            return
        for line in (content.splitlines()[-n:] if n > 0 else []):
            print(line)

    def cmd_wc(self, args):
        """Count lines, words, and bytes in a file"""
        if not args:
            print(f"{Colors.RED}Usage: wc <file>{Colors.RESET}")
            return
        content = self.fs_manager.read_file(args[0])
        if content is None:
            print(f"{Colors.RED}wc: no such file: {args[0]}{Colors.RESET}")
            return
        lines = len(content.splitlines())
        words = len(content.split())
        nbytes = len(content.encode('utf-8'))
        print(f"  {lines:5d} {words:6d} {nbytes:7d} {args[0]}")

    def cmd_sysinfo(self, args):
        """Alias for info"""
        self.cmd_info(args)

    def cmd_find(self, args):
        """Search files and directories"""
        if not args:
            print(f"{Colors.RED}Usage: find <pattern> [path]{Colors.RESET}")
            return
        pattern = args[0]
        start = args[1] if len(args) > 1 else None
        hits = self.fs_manager.find(pattern, start)
        if not hits:
            print(f"No matches for '{pattern}'")
            return
        for path, typ in hits:
            print(f"{'📁' if typ == 'dir' else '📄'}  {path}")

    def cmd_calc(self, args):
        """Safe arithmetic calculator"""
        if not args:
            print(f"{Colors.RED}Usage: calc <expression>{Colors.RESET}")
            return
        import ast, operator
        expr = ' '.join(args)
        ops = {
            ast.Add: operator.add, ast.Sub: operator.sub,
            ast.Mult: operator.mul, ast.Div: operator.truediv,
            ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
            ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos,
        }
        def eval_node(node):
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                return node.value
            if isinstance(node, ast.BinOp) and type(node.op) in ops:
                left_val = eval_node(node.left)
                right_val = eval_node(node.right)
                if isinstance(node.op, ast.Pow) and (abs(right_val) > 1000 or (abs(left_val) > 1e6 and right_val > 20)):
                    raise ValueError("exponent too large")
                return ops[type(node.op)](left_val, right_val)
            if isinstance(node, ast.UnaryOp) and type(node.op) in ops:
                return ops[type(node.op)](eval_node(node.operand))
            raise ValueError("unsupported expression")
        try:
            res = eval_node(ast.parse(expr, mode='eval').body)
            print(f"{expr} = {res}")
        except Exception as e:
            print(f"{Colors.RED}calc: {e}{Colors.RESET}")

    def cmd_env(self, args):
        """Show or set environment variables"""
        if args and '=' in args[0]:
            k, _, v = ' '.join(args).partition('=')
            self.env[k.strip()] = v.strip()
        else:
            for k, v in sorted(self.env.items()):
                print(f"{k}={v}")

    def cmd_tree(self, args):
        """Directory tree"""
        path = args[0] if args else None
        print(self.fs_manager.resolve(path))
        for line in self.fs_manager.tree(path):
            print(line)
        print()
    
    def cmd_alias(self, args):
        """Show/set aliases"""
        if args and '=' in ' '.join(args):
            name, _, value = ' '.join(args).partition('=')
            self.aliases[name.strip()] = value.strip().strip('"\'')
        else:
            for name, value in self.aliases.items():
                print(f"alias {name}='{value}'")
    
    def cmd_echo(self, args):
        """Print text"""
        print(' '.join(args))
    
    def cmd_sleep(self, args):
        """Sleep"""
        try:
            time.sleep(float(args[0]) if args else 1)
        except (ValueError, KeyboardInterrupt):
            pass
    
    def cmd_reboot(self, args):
        """Reboot (simulated)"""
        print(f"{Colors.YELLOW}Rebooting...{Colors.RESET}")
        self.command_history.clear()
        self.fs_manager.current_path = '/'
        self.print_banner()
    
    def cmd_shutdown(self, args):
        """Shutdown"""
        self.cmd_exit(args)
    
    def cmd_clear(self, args):
        """Clear màn hình"""
        print("\033[2J\033[H", end='')
    
    def cmd_uptime(self, args):
        """Show uptime"""
        print(f"System uptime: {self.monitor.get_uptime()}")
    
    def cmd_history(self, args):
        """Show command history"""
        print()
        for i, cmd in enumerate(self.command_history[-20:], 1):
            print(f"{i:3d}  {cmd}")
        print()
    
    def cmd_exit(self, args):
        """Exit shell"""
        print(f"\n{Colors.CYAN}Shutting down shell...{Colors.RESET}")
        self.monitor.stop_monitoring()
        if readline is not None:
            try:
                readline.write_history_file(self.history_file)
            except OSError:
                pass
        print(f"{Colors.GREEN}Goodbye!{Colors.RESET}\n")
        self.running = False
    
    def _run_single_stage(self, parts, stdin_text=None):
        if not parts:
            return
        if parts[0] in self.aliases:
            parts = shlex.split(self.aliases[parts[0]]) + parts[1:]
        cmd = parts[0].lower()
        args = parts[1:]

        # Built-in pipe filters when stdin_text is provided
        if stdin_text is not None:
            lines = stdin_text.splitlines()
            if cmd == 'grep':
                pattern = args[0] if args else ''
                for line in lines:
                    if pattern in line:
                        print(line)
                return
            if cmd == 'wc':
                words = sum(len(l.split()) for l in lines)
                print(f"{len(lines):6d} {words:6d} {len(stdin_text):6d}")
                return
            if cmd == 'head':
                n = int(args[0]) if args and args[0].isdigit() else 10
                for line in lines[:n]:
                    print(line)
                return
            if cmd == 'tail':
                n = int(args[0]) if args and args[0].isdigit() else 10
                for line in lines[-n:]:
                    print(line)
                return

        method_name = f"cmd_{cmd}"
        if hasattr(self, method_name):
            try:
                method = getattr(self, method_name)
                method(args)
            except Exception as e:
                print(f"{Colors.RED}Error: {e}{Colors.RESET}")
        else:
            print(f"{Colors.RED}Unknown command: {cmd}{Colors.RESET}")
            print(f"Type {Colors.YELLOW}'help'{Colors.RESET} for available commands.")

    def execute_command(self, command_line):
        """Execute command with shlex quoting, pipes (|), and redirection (> / >>)"""
        if not command_line.strip():
            return

        # Save to history
        self.command_history.append(command_line)

        try:
            tokens = shlex.split(command_line)
        except ValueError as e:
            print(f"{Colors.RED}Parse error: {e}{Colors.RESET}")
            return
        if not tokens:
            return

        # Handle output redirection (> or >>) at the end of the pipeline
        redirect_mode = None
        redirect_target = None
        if len(tokens) >= 2 and tokens[-2] in ('>', '>>'):
            redirect_mode = tokens[-2]
            redirect_target = tokens[-1]
            tokens = tokens[:-2]
            if not tokens:
                print(f"{Colors.RED}Syntax error: missing command before {redirect_mode}{Colors.RESET}")
                return

        # Split pipeline stages on '|'
        stages = []
        current = []
        for tok in tokens:
            if tok == '|':
                if not current:
                    print(f"{Colors.RED}Syntax error near unexpected token '|' {Colors.RESET}")
                    return
                stages.append(current)
                current = []
            else:
                current.append(tok)
        if current:
            stages.append(current)

        # Execute pipeline
        piped_data = None
        for idx, stage in enumerate(stages):
            need_capture = (idx < len(stages) - 1) or (redirect_target is not None)
            if need_capture:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    self._run_single_stage(stage, stdin_text=piped_data)
                piped_data = buf.getvalue()
            else:
                self._run_single_stage(stage, stdin_text=piped_data)

        # Write redirected output into the simulated VFS
        if redirect_target is not None:
            content = piped_data or ''
            if redirect_mode == '>>':
                existing = self.fs_manager.read_file(redirect_target)
                if existing is not None:
                    content = existing + content
            if not self.fs_manager.write_file(redirect_target, content):
                print(f"{Colors.RED}Redirection failed: cannot write '{redirect_target}'{Colors.RESET}")

    def run(self):
        """Main shell loop"""
        self.print_banner()
        
        while self.running:
            try:
                prompt = f"{Colors.GREEN}{Colors.BOLD}MiniOS{Colors.RESET}:{Colors.BLUE}{self.fs_manager.current_path}{Colors.RESET}$ "
                command = input(prompt)
                self.execute_command(command)
            except KeyboardInterrupt:
                print(f"\n{Colors.YELLOW}Use 'exit' to quit.{Colors.RESET}")
            except EOFError:
                break
            except Exception as e:
                print(f"{Colors.RED}Error: {e}{Colors.RESET}")

# ========== Main Entry Point ==========
def main():
    """Entry point"""
    try:
        shell = MiniOSShell()
        shell.run()
    except Exception as e:
        print(f"Fatal error: {e}", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
