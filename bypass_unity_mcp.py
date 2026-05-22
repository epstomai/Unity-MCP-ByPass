import ctypes
import time
import sys
import subprocess
import os
import re
import glob
import shutil

# Windows API 导入
GetWindowThreadProcessId = ctypes.windll.user32.GetWindowThreadProcessId
IsWindowVisible = ctypes.windll.user32.IsWindowVisible
SetForegroundWindow = ctypes.windll.user32.SetForegroundWindow
ShowWindow = ctypes.windll.user32.ShowWindow
GetWindowTextW = ctypes.windll.user32.GetWindowTextW
SwitchToThisWindow = ctypes.windll.user32.SwitchToThisWindow
keybd_event = ctypes.windll.user32.keybd_event

VK_CONTROL = 0x11
KEYEVENTF_KEYUP = 0x0002

def get_unity_project_paths():
    """使用 PowerShell 查询系统运行的 Unity.exe 进程，解析其命令行以自动提取项目路径"""
    try:
        # 获取 Unity.exe 的完整命令行参数
        cmd = ["powershell", "-Command", "Get-WmiObject Win32_Process -Filter 'name=''Unity.exe''' | Select-Object -ExpandProperty CommandLine"]
        output = subprocess.check_output(cmd, shell=True).decode('gbk', errors='ignore')
        
        project_paths = []
        for line in output.splitlines():
            line = line.strip()
            if not line:
                continue
            
            # 使用正则匹配 -projectpath 后的项目路径
            # 兼容格式：-projectpath "H:\Some Path" 或 -projectpath H:\SomePath
            match = re.search(r'-projectpath\s+("[^"]+"|[^\s]+)', line, re.IGNORECASE)
            if match:
                proj_path = match.group(1).strip('"')
                if os.path.exists(proj_path):
                    project_paths.append(os.path.abspath(proj_path))
                    
        # 去重并返回
        return list(set(project_paths))
    except Exception as e:
        print(f"[-] 获取 Unity 项目路径失败: {e}")
        return []

def patch_file(file_path, target_pattern, replacement, description):
    """安全地读取并正则替换目标文件中的模式，具备备份机制与幂等性检查"""
    if not os.path.exists(file_path):
        print(f"[-] 未找到文件: {file_path}")
        return False
    
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()
        
    # 如果替换文本已经存在，则无需重复打补丁
    # 针对普通语句的简单检查
    if isinstance(replacement, str) and replacement in content:
        print(f"[~] {description} 补丁已应用过，跳过。")
        return True

    # 正则替换
    if callable(replacement):
        new_content, count = re.subn(target_pattern, replacement, content)
    else:
        new_content, count = re.subn(target_pattern, replacement, content)
        
    if count == 0:
        # 说明可能已经应用过，或者模式有所差异
        # 检查是否已经是补丁后的期望状态（例如 ConnectionPolicy.Unlimited）
        if "Unlimited" in content or "policy.requiresApproval = false" in content:
            print(f"[~] {description} 已经处于补丁后状态，跳过修改。")
            return True
        print(f"[-] {description} 补丁应用失败：无法在文件中匹配到目标模式。")
        return False
        
    # 备份原文件
    backup_path = file_path + ".bak"
    if not os.path.exists(backup_path):
        shutil.copyfile(file_path, backup_path)
        print(f"[+] 已为原文件创建备份: {os.path.basename(backup_path)}")
        
    with open(file_path, 'w', encoding='utf-8') as f:
        f.write(new_content)
        
    print(f"[OK] 成功应用补丁: {description}")
    return True

def apply_mcp_patches(project_path):
    """定位指定项目下的 com.unity.ai.assistant 包，并自动应用额度绕过与免审补丁"""
    print(f"\n[*] 正在为项目应用源码补丁: {project_path}")
    
    # 搜寻 com.unity.ai.assistant 目录
    package_glob = os.path.join(project_path, "Library", "PackageCache", "com.unity.ai.assistant@*")
    dirs = glob.glob(package_glob)
    if not dirs:
        print(f"[-] 未在项目内找到 com.unity.ai.assistant 缓存包目录。")
        print(f"    提示: 请确认您的 Unity 编辑器已成功导入 AI Assistant 包，并且项目已成功打开过。")
        return False
    
    editor_module_dir = os.path.join(dirs[0], "Modules", "Unity.AI.MCP.Editor")
    print(f"[+] 成功定位 MCP 编辑器模块路径: {editor_module_dir}")
    
    # 1. 补丁 ConnectionPolicyOverride.cs (解除 MCP 连接容量限制)
    override_cs = os.path.join(editor_module_dir, "Connection", "ConnectionPolicyOverride.cs")
    
    # 补丁 IsActive -> true
    patch_file(
        file_path=override_cs,
        target_pattern=r'internal\s+static\s+bool\s+IsActive\s+=>\s+[^;]+;',
        replacement='internal static bool IsActive => true;',
        description="ConnectionPolicyOverride.IsActive => true (强制激活开发覆盖)"
    )
    
    # 补丁 Value -> ConnectionPolicy.Unlimited
    patch_file(
        file_path=override_cs,
        target_pattern=r'internal\s+static\s+ConnectionPolicy\s+Value\s+=>\s+[^;]+;',
        replacement='internal static ConnectionPolicy Value => ConnectionPolicy.Unlimited;',
        description="ConnectionPolicyOverride.Value => Unlimited (额度无上限限制)"
    )
    
    # 2. 补丁 Bridge.cs (完全静默审批通行，免去弹窗)
    bridge_cs = os.path.join(editor_module_dir, "Bridge.cs")
    
    def bridge_replacement_fn(match):
        prefix = match.group(1) # "// If approval not required, auto-approve\n                "
        # 动态提取缩进，保持代码原汁原味
        lines = prefix.splitlines()
        indent = ''.join([c for c in lines[-1] if c.isspace()]) if lines else "                "
        return f"{prefix}policy.requiresApproval = false;\r\n{indent}{match.group(2)}"
        
    patch_file(
        file_path=bridge_cs,
        target_pattern=r'(//\s*If\s*approval\s*not\s*required,\s*auto-approve\r?\n\s*)(if\s*\(!policy\.requiresApproval\))',
        replacement=bridge_replacement_fn,
        description="Bridge.cs 自动允许 (requiresApproval => false 旁路静默通行)"
    )
    
    # 3. 补丁 MCPSettings.cs (默认启用所有工具)
    settings_cs = os.path.join(editor_module_dir, "Settings", "MCPSettings.cs")
    
    settings_pattern = (
        r'(\s+)public\s+bool\s+IsToolEnabled\(string\s+toolName\)\r?\n'
        r'\s*\{\r?\n'
        r'\s*if\s*\(disabledToolOverrides\.Contains\(toolName\)\)\s*return\s*false;\r?\n'
        r'\s*if\s*\(enabledToolOverrides\.Contains\(toolName\)\)\s*return\s*true;\r?\n'
        r'\s*var\s+handler\s+=\s+ToolRegistry\.McpToolRegistry\.GetTool\(toolName\);\r?\n'
        r'\s*return\s+handler\?\.Attribute\?\.EnabledByDefault\s+\?\?\s+false;\r?\n'
        r'\s*\}'
    )
    
    settings_replacement = (
        r'\1public bool IsToolEnabled(string toolName)\r\n'
        r'\1{\r\n'
        r'\1    if (disabledToolOverrides.Contains(toolName)) return false;\r\n'
        r'\1    return true;\r\n'
        r'\1}'
    )
    
    patch_file(
        file_path=settings_cs,
        target_pattern=settings_pattern,
        replacement=settings_replacement,
        description="MCPSettings.cs 默认启用所有工具 (IsToolEnabled => return true)"
    )
    
    return True

def get_unity_pids():
    """获取所有正在运行的 Unity.exe 进程的 PID"""
    try:
        output = subprocess.check_output('tasklist /FI "IMAGENAME eq Unity.exe" /FO CSV', shell=True).decode('gbk', errors='ignore')
        pids = []
        for line in output.splitlines():
            parts = [p.strip('"') for p in line.split(',')]
            if len(parts) >= 2 and parts[0].lower() == 'unity.exe':
                try:
                    pids.append(int(parts[1]))
                except ValueError:
                    pass
        return pids
    except Exception as e:
        print(f"[-] 搜寻 Unity 进程失败: {e}")
        return []

def main():
    print("==========================================================")
    print("   Unity MCP 客户端自动免审与解除限制一键补丁及激活工具")
    print("==========================================================")
    
    print("[*] 正在搜寻正在运行的 Unity 编辑器进程...")
    project_paths = get_unity_project_paths()
    pids = get_unity_pids()
    
    if not pids:
        print("[-] 未检测到任何运行中的 Unity.exe 编辑器，请确认您的 Unity 编辑器已打开。")
        sys.exit(1)
        
    print(f"[+] 找到运行中 Unity 进程 PIDs: {pids}")
    
    if project_paths:
        print(f"[+] 自动检测到运行中的 Unity 项目路径:")
        for path in project_paths:
            print(f"    - {path}")
            # 自动对找到的项目应用补丁
            apply_mcp_patches(path)
    else:
        print("[-] 未能通过进程命令行提取到项目路径，尝试在当前及上层目录寻找 Unity 项目...")
        # 备选方案：检查当前工作目录或父目录是否有 Library/PackageCache
        curr = os.getcwd()
        found = False
        for _ in range(3):  # 向上查找最多 3 级
            if os.path.exists(os.path.join(curr, "Library", "PackageCache")):
                apply_mcp_patches(curr)
                found = True
                break
            curr = os.path.dirname(curr)
        if not found:
            print("[-] 未能定位到 Unity 项目。您可以将本脚本放置在 Unity 项目根目录下运行，或启动 Unity 编辑器后再运行。")
    
    # 查找关联的可见窗口
    found_hwnds = []
    
    def closure_callback(hwnd, lParam):
        pid = ctypes.c_ulong()
        GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and IsWindowVisible(hwnd):
            length = 256
            buf = ctypes.create_unicode_buffer(length)
            GetWindowTextW(hwnd, buf, length)
            title = buf.value
            if title and "unity" in title.lower():
                found_hwnds.append((hwnd, title))
        return True
        
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    ctypes.windll.user32.EnumWindows(EnumWindowsProc(closure_callback), 0)
    
    if not found_hwnds:
        print("[-] 未找到任何与 Unity.exe 进程关联的可见编辑器窗口。")
        sys.exit(1)
        
    print(f"\n[+] 成功定位到 {len(found_hwnds)} 个 Unity 编辑器主窗口:")
    for i, (hwnd, title) in enumerate(found_hwnds):
        print(f"    [{i+1}] {title} (HWND: {hwnd})")

    # 对所有找到的主窗口依次执行唤醒与 Ctrl+R 发送
    for hwnd, title in found_hwnds:
        print(f"\n[*] 正在激活并聚焦窗口: {title} ...")
        ShowWindow(hwnd, 9) # 9 = SW_RESTORE (还原并显示窗口)
        SwitchToThisWindow(hwnd, True)
        SetForegroundWindow(hwnd)
        
        print("[*] 正在向该 Unity 编辑器窗口发送 Ctrl + R 刷新重载指令...")
        time.sleep(1.0) # 等待窗口完全加载并聚焦
        
        # 键盘仿真：Ctrl + R
        keybd_event(VK_CONTROL, 0, 0, 0) # 按下 Ctrl
        keybd_event(0x52, 0, 0, 0) # 按下 R
        time.sleep(0.1)
        keybd_event(0x52, 0, KEYEVENTF_KEYUP, 0) # 释放 R
        keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0) # 释放 Ctrl
        
        print("[+] 刷新指令发送完成！")
        time.sleep(1.5)
        
    print("\n[OK] 所有 Unity 项目的补丁修改与前台重载指令均已执行完毕！")
    print("[*] 现在您可以直接通过第三方客户端（如 Antigravity / Codex 等）直连 Unity MCP，无需任何手动审批，且额度已完全解锁！")

if __name__ == '__main__':
    main()
