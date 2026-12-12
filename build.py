#!/usr/bin/env python3
"""
SmartTable 跨平台自动化构建脚本
支持自动生成 Windows EXE 文件属性信息
版本号由 version.json 统一管理
"""

import subprocess
import os
import sys
import json  # 新增：用于解析 version.json
import shutil
import re  # 用于同步反馈模块版本号
import argparse
import time
import platform
from pathlib import Path
from datetime import datetime

# ===== 版本号集中管理（从 version.json 动态读取）=====
VERSION_FILE = Path(__file__).parent / 'version.json'

def load_version():
    """
    从 version.json 加载版本信息（唯一真实来源）

    Returns:
        dict: 包含版本号、产品信息等的字典

    Raises:
        SystemExit: 当文件不存在或格式错误时退出程序
    """
    if not VERSION_FILE.exists():
        log(f'❌ 错误: version.json 不存在', 'ERROR')
        log(f'   请在项目根目录创建 version.json', 'ERROR')
        log(f'\n示例内容:', 'INFO')
        example = {
            "version": "0.0.1",
            "product_name": "Your Product",
            "company_name": "Your Company",
            "copyright": f"Copyright © {datetime.now().year} Your Company. All rights reserved.",
            "description": {
                "zh_CN": "产品描述",
                "en_US": "Product description"
            }
        }
        print(json.dumps(example, indent=2, ensure_ascii=False))
        sys.exit(1)

    try:
        with open(VERSION_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        log(f'❌ 错误: version.json 格式无效', 'ERROR')
        log(f'   位置: 第 {e.lineno} 行, 第 {e.colno} 列', 'ERROR')
        log(f'   详情: {e.msg}', 'ERROR')
        sys.exit(1)

    # 校验必填字段
    required_fields = ['version', 'product_name', 'company_name']
    missing = [f for f in required_fields if f not in data]
    if missing:
        log(f'❌ 错误: version.json 缺少必填字段: {", ".join(missing)}', 'ERROR')
        sys.exit(1)

    return data


def parse_version_tuple(version_str):
    """
    将版本字符串转换为元组格式

    Args:
        version_str: 如 "1.2.3"

    Returns:
        tuple: 如 (1, 2, 3, 0) 用于 Windows 版本资源
    """
    parts = list(map(int, version_str.split('.')))
    return tuple(parts + [0] * (4 - len(parts)))


# 启动时立即加载一次（全局单例）
_VERSION_DATA = load_version()
VERSION = _VERSION_DATA['version']  # "1.2.3"
PRODUCT_NAME = _VERSION_DATA['product_name']  # 产品名（启动横幅/前端反馈模块同步的唯一来源）
FILE_VERSION_TUPLE = parse_version_tuple(VERSION)  # (1, 2, 3, 0)
PRODUCT_VERSION_TUPLE = FILE_VERSION_TUPLE

PROJECT_NAME = "SmartTable"
PROJECT_ROOT = Path(__file__).parent.absolute()
FRONTEND_DIR = PROJECT_ROOT / "smart-table"
BACKEND_DIR = PROJECT_ROOT / "smarttable-backend"
DIST_DIR = FRONTEND_DIR / "dist"
RELEASE_DIR = PROJECT_ROOT / "release"
SPEC_FILE = PROJECT_ROOT / "smarttable.spec"
VERSION_INFO_FILE = BACKEND_DIR / "version_info.txt"

# ===== PyArmor 加密产物目录 =====
# 加密 app/ 包后输出到此处，PyInstaller 从该目录收集加密代码
# 源码目录 smarttable-backend/ 保持不变，不会被加密产物覆盖
PYARMOR_DIR = BACKEND_DIR / "dist" / "pyarmor"
# PyArmor 可执行文件路径（encrypt.ps1 中定义的 trial 版本路径）
PYARMOR_EXE = r"C:\Users\Administrator\AppData\Local\Python\pythoncore-3.12-64\Scripts\pyarmor.exe"

# ===== 版本信息配置（从 version.json 动态生成）=====
VERSION_INFO = {
    'file_version': FILE_VERSION_TUPLE,
    'product_version': PRODUCT_VERSION_TUPLE,
    'file_description': {
        'zh_CN': f'{_VERSION_DATA["description"]["zh_CN"]} v{VERSION}',
        'en_US': f'{_VERSION_DATA["description"]["en_US"]} v{VERSION}',
    },
    'product_name': _VERSION_DATA.get('product_name', 'SmartTable'),
    'company_name': _VERSION_DATA.get('company_name', 'SmartTable Team'),
    'copyright': _VERSION_DATA.get('copyright', '').format(year=datetime.now().year),
    'comments': {
        'zh_CN': _VERSION_DATA.get('description', {}).get('zh_CN', ''),
        'en_US': _VERSION_DATA.get('description', {}).get('en_US', ''),
    },
    'original_filename': _VERSION_DATA.get('metadata', {}).get('original_filename', 'SmartTable.exe'),
    'internal_name': _VERSION_DATA.get('metadata', {}).get('internal_name', 'smarttable'),
    'private_build': 'PyInstaller Packaged Application',
    'special_build': f'Production Release v{VERSION} with SQLite + Redis Integration',
}

PLATFORMS = {
    'windows': {'exe_name': 'SmartTable.exe', 'display_name': 'Windows',
                'redis_src': PROJECT_ROOT / 'tools' / 'redis-windows' / 'redis-server.exe',
                'redis_dest': 'redis-server.exe'},
    'linux': {'exe_name': 'smarttable', 'display_name': 'Linux',
              'redis_src': PROJECT_ROOT / 'tools' / 'redis-linux' / 'redis-server',
              'redis_dest': 'redis-server'}
}


def log(message, level='INFO'):
    timestamp = datetime.now().strftime('%H:%M:%S')
    print(f'[{timestamp}] [{level}] {message}')


def run_command(cmd, cwd=None, capture=False, check=True, env=None):
    """
    执行 shell 命令
    Args:
        cmd: 命令列表或字符串
        cwd: 工作目录
        capture: 是否捕获输出
        check: 非零退出码是否终止脚本（capture=True 时才生效；为 False 时调用方自行判断 result.returncode）
        env: 子进程环境变量字典（默认继承当前进程环境）
    Returns:
        CompletedProcess
    """
    # Windows 兼容性处理：cmd 为列表时，在 Windows 上需要 shell=True 才能执行 .cmd 脚本
    is_windows = platform.system() == 'Windows'
    
    kwargs = {
        'cwd': cwd or PROJECT_ROOT,
        'shell': isinstance(cmd, str) or (is_windows and isinstance(cmd, list)),
        'text': True,
        # 关键：Windows 默认 GBK 编码，PyArmor / Python 控制台输出是 UTF-8，
        # 不指定 encoding 会导致 UnicodeDecodeError（0x93 / 0xaf 等字节在 GBK 下非法）
        'encoding': 'utf-8',
        'errors': 'replace',
    }
    if env is not None:
        kwargs['env'] = env
    if capture:
        kwargs['stdout'] = subprocess.PIPE
        kwargs['stderr'] = subprocess.PIPE
    result = subprocess.run(cmd, **kwargs)
    if result.returncode != 0:
        if capture and check:
            log(f'命令失败: {result.stderr}', 'ERROR')
            sys.exit(1)
        elif not capture:
            # 非捕获模式下仍让 subprocess 抛异常（subprocess.run 默认 check=False，
            # 我们显式处理：check=True 时 sys.exit(1)，check=False 时静默返回）
            if check:
                sys.exit(result.returncode)
    return result


def generate_version_info():
    """
    自动生成 Windows 版本信息文件 (version_info.txt)
    
    该文件用于 PyInstaller 打包时设置 EXE 文件的属性信息：
    - 文件说明 (FileDescription)
    - 文件版本 (FileVersion)
    - 产品名称 (ProductName)
    - 产品版本 (ProductVersion)
    - 版权信息 (LegalCopyright)
    - 公司名 (Company Name)
    - 注释 (Comments)
    
    Returns:
        bool: 是否成功生成
    """
    log('生成 Windows 版本信息...', 'STEP')
    
    try:
        # 获取当前日期
        now = datetime.now()
        
        # 构建版本号元组
        fv = VERSION_INFO['file_version']      # FileVersion
        pv = VERSION_INFO['product_version']   # ProductVersion
        
        version_content = f'''# UTF-8
#
# SmartTable Windows Version Info
# Auto-generated by build.py on {now.strftime('%Y-%m-%d %H:%M:%S')}
# Version: {VERSION}
#

VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={fv},
    prodvers={pv},
    mask=0x3f,
    flags=0x0,
    os=0x40004,  # VOS_NT Windows NT
    subtype=0x0,  # VFT_APP Application
    date=({now.year}, {now.month}, {now.day}),
  ),

  kids=[
    StringFileInfo(
      [
        StringTable(
          '080404B0',  # 简体中文 + Unicode
          'FileDescription': '{VERSION_INFO["file_description"]["zh_CN"]}',
          'FileVersion': '{".".join(map(str, fv))}',
          'InternalName': '{VERSION_INFO["internal_name"]}',
          'LegalCopyright': '{VERSION_INFO["copyright"]}',
          'OriginalFilename': '{VERSION_INFO["original_filename"]}',
          'ProductName': '{VERSION_INFO["product_name"]}',
          'ProductVersion': '{".".join(map(str, pv))}',
          'Company Name': '{VERSION_INFO["company_name"]}',
          'Comments': '{VERSION_INFO["comments"]["zh_CN"]}',
          'Private Build': '{VERSION_INFO["private_build"]}',
          'Special Build': '{VERSION_INFO["special_build"]}',
        ),
        StringTable(
          '040904B0',  # 英语(美国) + Unicode
          'FileDescription': '{VERSION_INFO["file_description"]["en_US"]}',
          'FileVersion': '{".".join(map(str, fv))}',
          'InternalName': '{VERSION_INFO["internal_name"]}',
          'LegalCopyright': '{VERSION_INFO["copyright"]}',
          'OriginalFilename': '{VERSION_INFO["original_filename"]}',
          'ProductName': '{VERSION_INFO["product_name"]}',
          'ProductVersion': '{".".join(map(str, pv))}',
          'Company Name': '{VERSION_INFO["company_name"]}',
          'Comments': '{VERSION_INFO["comments"]["en_US"]}',
          'Private Build': '{VERSION_INFO["private_build"]}',
          'Special Build': '{VERSION_INFO["special_build"]}',
        ),
      ]
    ),
    VarFileInfo(
      [VarStruct('Translation', [1033, 1200]),  # 简体中文
       VarStruct('Translation', [1033, 1252]),  # 简体中文(代码页)
       VarStruct('Translation', [2052, 1200]),  # 英语(美国)
       VarStruct('Translation', [2052, 1252]),  # 英语(美国)(代码页)
      ]
    ),
  ]
)
'''
        
        # 写入文件
        with open(VERSION_INFO_FILE, 'w', encoding='utf-8') as f:
            f.write(version_content)
        
        log(f'✅ 版本信息文件已生成: {VERSION_INFO_FILE}', 'SUCCESS')
        log(f'   文件说明: {VERSION_INFO["file_description"]["zh_CN"][:40]}')
        log(f'   文件版本: {".".join(map(str, fv))}')
        log(f'   产品版本: {".".join(map(str, pv))}')
        log(f'   版权: {VERSION_INFO["copyright"][:50]}')
        
        return True

    except Exception as e:
        log(f'❌ 生成版本信息失败: {e}', 'ERROR')
        return False


def sync_package_json():
    """
    将 version.json 的版本号同步到 package.json

    仅当版本不同时才写入，避免不必要的文件变更。
    这确保了前端 npm 生态系统的版本一致性。
    """
    pkg_path = FRONTEND_DIR / 'package.json'

    if not pkg_path.exists():
        log(f'⚠️ package.json 不存在，跳过同步', 'WARNING')
        return False

    try:
        with open(pkg_path, 'r', encoding='utf-8') as f:
            pkg_data = json.load(f)

        current_version = pkg_data.get('version', '')

        if current_version == VERSION:
            log(f'✓ package.json 版本已是最新 ({VERSION})', 'SUCCESS')
            return True

        # 更新版本号
        pkg_data['version'] = VERSION

        with open(pkg_path, 'w', encoding='utf-8') as f:
            json.dump(pkg_data, f, indent=2, ensure_ascii=False)
            f.write('\n')  # 确保文件以换行符结尾

        log(f'✅ 已同步 package.json: {current_version} → {VERSION}', 'SUCCESS')
        return True

    except Exception as e:
        log(f'⚠️ 同步 package.json 失败: {e}', 'WARNING')
        return False


def sync_feedback_version():
    """
    将 version.json 的版本号与产品名同步到前端反馈模块 feedback.ts

    feedback.ts 中定义常量 APP_VERSION 与 APP_NAME，用于"问题反馈"功能
    自动附带当前应用版本号与产品名。构建时强制用 version.json 的真实值
    覆盖，确保打包产物中反馈携带的版本号/产品名始终与 version.json 一致。

    仅当内容不同时才写入，避免不必要的文件变更。
    """
    feedback_path = FRONTEND_DIR / 'src' / 'utils' / 'feedback.ts'

    if not feedback_path.exists():
        log(f'⚠️ feedback.ts 不存在，跳过反馈模块同步', 'WARNING')
        return False

    try:
        with open(feedback_path, 'r', encoding='utf-8') as f:
            content = f.read()

        changed = False

        # 同步 APP_NAME <- version.json product_name
        # 匹配: export const APP_NAME = "SmartTable";
        name_pattern = r'(export const APP_NAME\s*=\s*)(["\'])([^"\']+)(["\'])'
        name_match = re.search(name_pattern, content)
        if not name_match:
            log(f'⚠️ 未在 feedback.ts 中找到 APP_NAME 常量，跳过产品名同步', 'WARNING')
        elif name_match.group(3) != PRODUCT_NAME:
            content = re.sub(
                name_pattern,
                lambda m: f'{m.group(1)}{m.group(2)}{PRODUCT_NAME}{m.group(4)}',
                content,
                count=1,
            )
            log(f'✅ 已同步 feedback.ts APP_NAME: {name_match.group(3)} → {PRODUCT_NAME}', 'SUCCESS')
            changed = True
        else:
            log(f'✓ feedback.ts APP_NAME 已是最新 ({PRODUCT_NAME})', 'SUCCESS')

        # 同步 APP_VERSION <- version.json version
        # 匹配: export const APP_VERSION = "x.y.z";
        pattern = r'(export const APP_VERSION\s*=\s*)(["\'])([^"\']+)(["\'])'
        match = re.search(pattern, content)
        if not match:
            log(f'⚠️ 未在 feedback.ts 中找到 APP_VERSION 常量，跳过同步', 'WARNING')
        else:
            current_version = match.group(3)
            if current_version == VERSION:
                log(f'✓ feedback.ts 版本已是最新 ({VERSION})', 'SUCCESS')
            else:
                content = re.sub(
                    pattern,
                    lambda m: f'{m.group(1)}{m.group(2)}{VERSION}{m.group(4)}',
                    content,
                    count=1,
                )
                log(f'✅ 已同步 feedback.ts: {current_version} → {VERSION}', 'SUCCESS')
                changed = True

        if changed:
            with open(feedback_path, 'w', encoding='utf-8') as f:
                f.write(content)

        return True

    except Exception as e:
        log(f'⚠️ 同步 feedback.ts 失败: {e}', 'WARNING')
        return False


def check_prerequisites(skip_frontend=False):
    log('检查前置条件...', 'STEP')
    if not skip_frontend:
        for cmd, name in [('node', 'Node.js'), ('pnpm', 'pnpm')]:
            try:
                r = run_command([cmd, '--version'], capture=True)
                log(f'{name}: {r.stdout.strip()}')
            except: log(f'⚠️ {name} 未检测到（已跳过前端构建）', 'WARNING')

    r = run_command([sys.executable, '--version'], capture=True)
    log(f'Python: {r.stdout.strip()}')
    try:
        r = run_command([sys.executable, '-m', 'PyInstaller', '--version'], capture=True)
        log(f'PyInstaller: {r.stdout.strip()}')
    except: log('❌ PyInstaller 未安装！运行: pip install pyinstaller==6.3.0', 'ERROR'); sys.exit(1)
    log('✅ 前置检查通过', 'SUCCESS')


def clean_build_artifacts(skip_frontend=False):
    log('清理旧产物...', 'STEP')
    # 清理 PyInstaller 产物（添加错误处理，避免因文件锁定导致构建失败）
    for d in [PROJECT_ROOT / 'build', PROJECT_ROOT / 'dist', RELEASE_DIR]:
        if d.exists():
            try:
                shutil.rmtree(d)
                log(f'  删除: {d.relative_to(PROJECT_ROOT)}')
            except (PermissionError, OSError) as e:
                log(f'  ⚠️ 无法删除 {d.relative_to(PROJECT_ROOT)}: {e}', 'WARNING')
                log(f'     （可能有程序正在使用该目录，尝试继续构建...）', 'WARNING')
    
    # 只有在不跳过前端构建时才清理前端产物
    if not skip_frontend:
        if DIST_DIR.exists(): shutil.rmtree(DIST_DIR); log(f'  删除: {DIST_DIR.relative_to(PROJECT_ROOT)}')
    else:
        if DIST_DIR.exists():
            log(f'  ✓ 保留前端产物: {DIST_DIR}', 'SUCCESS')


def clean_and_recompile_backend_pyc():
    """
    清理 smarttable-backend/ 源码目录中残留的 __pycache__/ 和 *.pyc，
    然后立即用 python -m compileall 重新编译 pyc 预热。
    
    保护范围：跳过 .venv 虚拟环境，只清理业务源码和脚本。
    """
    log('清理后端 __pycache__/ 和 *.pyc ...', 'STEP')
    backend = BACKEND_DIR
    cleaned = 0

    # 1. 清理 __pycache__ 目录
    for pycache in backend.rglob('__pycache__'):
        if '.venv' in pycache.parts or 'node_modules' in pycache.parts:
            continue
        try:
            shutil.rmtree(pycache, ignore_errors=True)
            cleaned += 1
        except Exception:
            pass

    # 2. 清理散落的 .pyc 文件
    for pyc in backend.rglob('*.pyc'):
        if '.venv' in pyc.parts or 'node_modules' in pyc.parts:
            continue
        try:
            pyc.unlink(missing_ok=True)
            cleaned += 1
        except Exception:
            pass

    if cleaned > 0:
        log(f'  已清理 {cleaned} 个 __pycache__/ .pyc 残留', 'SUCCESS')
    else:
        log('  无残留，跳过清理', 'INFO')

    # 3. 立即重新编译 pyc 预热
    log('重新编译后端 .pyc 预热（python -m compileall）...', 'INFO')
    try:
        result = run_command(
            [sys.executable, '-m', 'compileall', '-q',
             'app/', 'migrations/',
             'run.py', 'init_db.py', 'create_tables.py',
             'docker/server_runner.py'],
            cwd=backend, capture=True, check=False
        )
        compiled = len([l for l in (result.stdout or '').splitlines()
                       if l.strip().endswith('.py')])
        log(f'  已重新编译 {compiled} 个 .pyc 模块', 'SUCCESS')
    except Exception as e:
        log(f'  ⚠ 重编译失败（不影响构建）: {e}', 'WARNING')


def encrypt_backend():
    """
    使用 PyArmor 加密 smarttable-backend/app/ 包，输出到 PYARMOR_DIR。
    
    加密范围：仅 app/ 包（trial 版只能加密 1 个顶层 resource）。
    run.py、migrations/、.env.example 等保持明文（Alembic 迁移需要 .py 源文件）。
    
    产物结构：
        PYARMOR_DIR/
        ├── app/                  ← 加密后的 .py
        ├── pyarmor_runtime_000000/  ← PyArmor runtime（.pyd on Windows, .so on Linux）
        ├── run.py                ← 明文入口
        └── .env.example
    """
    log('='*60, 'STEP'); log('PyArmor 加密后端代码', 'STEP'); log('='*60, 'STEP')
    t = time.time()

    # 检查 PyArmor 是否可用
    pyarmor_exe = Path(PYARMOR_EXE)
    if not pyarmor_exe.exists():
        # 尝试从 PATH 查找
        result = run_command(['where', 'pyarmor'], capture=True, check=False)
        if result.returncode == 0:
            pyarmor_exe = Path(result.stdout.strip().splitlines()[0])
            log(f'  从 PATH 找到 PyArmor: {pyarmor_exe}', 'INFO')
        else:
            log(f'❌ PyArmor 未找到！期望: {PYARMOR_EXE}', 'ERROR')
            log('   请先安装 PyArmor: pip install pyarmor', 'ERROR')
            sys.exit(1)

    # 清理旧产物
    if PYARMOR_DIR.exists():
        shutil.rmtree(PYARMOR_DIR)
        log(f'  清理旧加密产物: {PYARMOR_DIR}', 'INFO')
    PYARMOR_DIR.parent.mkdir(parents=True, exist_ok=True)

    # 运行 PyArmor gen
    # 注意：PyArmor trial 版 有 "big script" 限制（单文件 >32KB 会报错），
    # 所以 routes/*.py（API 路由定义，非核心业务逻辑）和一些 >32KB 的文件
    # 需要 --exclude 不加密。排除后这些文件在加密产物里不存在，
    # 后续用源码的版本补回去（因为它们不加密也无安全风险）。
    BIG_FILE_EXCLUDES = [
        '*/app/routes/admin.py',          # 34KB
        '*/app/routes/auth.py',           # 35KB
        '*/app/routes/approval_flows.py', # 45KB
        '*/app/routes/import_export.py',  # 37KB
        '*/app/routes/plugins.py',        # 40KB
        '*/app/routes/records.py',        # 76KB
        '*/app/routes/views.py',          # 33KB
        '*/app/routes/workflows.py',      # 52KB
        '*/app/init_app/_swagger_spec.py', # 34KB
    ]
    pyarmor_cmd = [
        str(pyarmor_exe), 'gen',
        '-O', str(PYARMOR_DIR),
        '-r',
        '--obf-code', '1',
        '--exclude', '*/tests/*',
        '--exclude', '*/test_*.py',
        '--exclude', '*/.env*',
        '--exclude', '*/Dockerfile*',
        '--exclude', '*.bak_before_split',
        '--exclude', '*/__pycache__/*',
    ]
    for pat in BIG_FILE_EXCLUDES:
        pyarmor_cmd += ['--exclude', pat]
    pyarmor_cmd += [str(BACKEND_DIR / 'app')]
    
    log(f'  运行 PyArmor gen (exclude {len(BIG_FILE_EXCLUDES)} 个大文件)...', 'INFO')
    result = run_command(pyarmor_cmd, capture=True, check=False)

    # PyArmor 可能通过 stderr 输出 INFO，需检查 stdout + stderr
    output = (result.stdout or '') + '\n' + (result.stderr or '')
    if result.returncode != 0:
        log(f'❌ PyArmor 加密失败 (exit={result.returncode})', 'ERROR')
        # 输出最后 20 行帮助排查
        lines = output.strip().splitlines()
        for line in lines[-20:]:
            log(f'  | {line}', 'ERROR')
        sys.exit(1)

    # 验证产物存在
    encrypted_app = PYARMOR_DIR / 'app' / '__init__.py'
    runtime_dir = None
    for d in PYARMOR_DIR.iterdir():
        if d.is_dir() and d.name.startswith('pyarmor_runtime'):
            runtime_dir = d
            break

    if not encrypted_app.exists():
        log(f'❌ 加密产物不完整：{encrypted_app} 缺失', 'ERROR')
        sys.exit(1)
    if not runtime_dir:
        log(f'❌ 加密产物不完整：pyarmor_runtime_000000/ 缺失', 'ERROR')
        sys.exit(1)

    # 复制入口文件（保持明文，不加密）
    # run.py 是原始单文件入口（43KB > PyArmor trial 版 32KB 限制，但 run.py 不加密所以无关）
    # 加密产物目录里放一份明文 run.py，spec pathex 会优先从加密目录收集 app 包，
    # 但 run.py 不在加密范围，PyInstaller 从 BACKEND_DIR 的源码收集它
    for f in ['run.py', 'create_tables.py']:
        src = BACKEND_DIR / f
        if src.exists():
            shutil.copy2(src, PYARMOR_DIR / f)
    log(f'  复制明文入口文件: run.py, create_tables.py', 'INFO')

    # 复制被 PyArmor --exclude 排除的大文件（超 32KB 的 routes/*.py 等）
    # 它们在加密产物里不存在，直接从源码复制明文版本
    copied_big = 0
    for pattern in BIG_FILE_EXCLUDES:
        # pattern 格式如 '*/app/routes/admin.py'，转为相对路径 smarttable-backend/app/routes/admin.py
        rel_path = pattern.replace('*/', '')  # 去掉通配符前缀
        src_file = BACKEND_DIR / rel_path
        dst_file = PYARMOR_DIR / rel_path
        if src_file.exists() and not dst_file.exists():
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            copied_big += 1
    if copied_big:
        log(f'  复制被排除的大 .py 文件（明文）: {copied_big} 个', 'INFO')

    # 复制 app/ 下加密产物缺失的非 Python 资源（PyArmor 只加密 .py，
    # 不会复制 .js/.html/.css/.json 等；plugins_sandbox/、script_runner/ 等运行时依赖）
    # 策略：遍历源码 app/ 所有文件，非 .py 且加密产物里不存在的才补过去
    #       —— 已加密的 .py 绝对不动，避免覆盖回源码明文
    src_app = BACKEND_DIR / 'app'
    dst_app = PYARMOR_DIR / 'app'
    copied_files = 0
    for src_file in src_app.rglob('*'):
        if not src_file.is_file():
            continue
        if src_file.suffix == '.py':
            continue  # .py 已被 PyArmor 加密输出，跳过
        # 跳过 __pycache__ 里的 pyc
        if '__pycache__' in src_file.parts:
            continue
        rel = src_file.relative_to(src_app)
        dst_file = dst_app / rel
        if not dst_file.exists():
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            copied_files += 1
    if copied_files > 0:
        log(f'  复制加密产物缺失的非 .py 资源文件: {copied_files} 个', 'INFO')

    # 验证加密产物可 import（关键验证步骤）
    log('  验证加密产物 import 测试...', 'INFO')
    test_script = (
        f'import sys; '
        f'sys.path.insert(0, r"{PYARMOR_DIR}"); '
        f'from app import create_app; '
        f'app = create_app(); '
        f'print(f"OK: {{len(list(app.blueprints))}} blueprints")'
    )
    verify = run_command(
        [sys.executable, '-c', test_script],
        capture=True, check=False, cwd=str(PYARMOR_DIR)
    )
    if verify.returncode != 0 or 'OK' not in (verify.stdout or ''):
        log(f'❌ 加密产物 import 验证失败', 'ERROR')
        log(f'   stdout: {verify.stdout}', 'ERROR')
        log(f'   stderr: {verify.stderr}', 'ERROR')
        sys.exit(1)
    log(f'  ✓ 加密产物验证通过: {verify.stdout.strip()}', 'SUCCESS')

    size = sum(f.stat().st_size for f in PYARMOR_DIR.rglob('*') if f.is_file()) / (1024*1024)
    log(f'✅ PyArmor 加密完成 ({time.time()-t:.1f}s, {size:.1f} MB)', 'SUCCESS')
    log(f'   产物目录: {PYARMOR_DIR}', 'SUCCESS')
    log(f'   Runtime : {runtime_dir.name}/', 'SUCCESS')


def build_frontend():
    log('='*60, 'STEP'); log('第 1 步：构建前端 (Vue + Vite)', 'STEP'); log('='*60, 'STEP')
    t = time.time()
    run_command(['pnpm', 'install'], cwd=FRONTEND_DIR)
    # 注入版本环境变量，让 Vite 插件生成 dist/version.json
    env = os.environ.copy()
    env['APP_VERSION'] = VERSION
    env['BUILD_TIME'] = datetime.now().isoformat()
    run_command(['pnpm', 'run', 'build'], cwd=FRONTEND_DIR, env=env)
    if not DIST_DIR.exists(): log('❌ 前端构建失败！', 'ERROR'); sys.exit(1)
    size = sum(f.stat().st_size for f in DIST_DIR.rglob('*') if f.is_file()) / (1024*1024)
    log(f'✅ 前端完成 ({time.time()-t:.1f}s, {size:.1f} MB)', 'SUCCESS')


def build_backend(platform):
    log('='*60, 'STEP'); log(f'第 2 步：构建 {PLATFORMS[platform]["display_name"]} 后端', 'STEP'); log('='*60, 'STEP')
    t = time.time()
    for d in [PROJECT_ROOT / 'build', PROJECT_ROOT / 'dist']:
        if d.exists(): shutil.rmtree(d)
    # PyInstaller .spec 文件中定义的 name 是 'SmartTable'（不带平台后缀）
    exe_name = 'SmartTable'  # 与 smarttable.spec 中的 name 保持一致
    cmd = [sys.executable, '-m', 'PyInstaller', '--clean', '-y', str(SPEC_FILE)]
    run_command(cmd)
    
    ext = '.exe' if platform == 'windows' else ''
    out = PROJECT_ROOT / 'dist' / f'{exe_name}{ext}'
    if not out.exists(): 
        # 尝试查找可能的变体
        candidates = list(PROJECT_ROOT.glob(f'dist/*{ext}')) or list(PROJECT_ROOT.glob(f'dist/{PROJECT_NAME}*{ext}'))
        if candidates:
            out = candidates[0]
            log(f'⚠️ 找到替代文件: {out.name}', 'WARNING')
        else:
            log(f'❌ 构建失败: 未找到可执行文件 (期望: {out})', 'ERROR')
            log(f'   dist/ 目录内容:', 'ERROR')
            dist_dir = PROJECT_ROOT / 'dist'
            if dist_dir.exists():
                for f in dist_dir.iterdir():
                    if f.is_file(): log(f'     - {f.name} ({f.stat().st_size/1e6:.1f} MB)', 'ERROR')
            sys.exit(1)
    size = out.stat().st_size / (1024*1024)
    log(f'✅ 后端完成 ({time.time()-t:.1f}s, {size:.1f} MB) -> {out}', 'SUCCESS')


def prepare_release_package(platform, skip_migrations=False):
    log('='*60, 'STEP'); log(f'第 3 步：准备 {PLATFORMS[platform]["display_name"]} 发布包', 'STEP'); log('='*60, 'STEP')
    info = PLATFORMS[platform]
    release_subdir = RELEASE_DIR / info['display_name']
    release_subdir.mkdir(parents=True, exist_ok=True)

    # 复制主程序
    ext = '.exe' if platform == 'windows' else ''
    # .spec 文件中的 name 是 'SmartTable'（不带平台后缀），与 build_backend 函数保持一致
    exe_name = 'SmartTable'
    src = PROJECT_ROOT / 'dist' / f'{exe_name}{ext}'
    
    if not src.exists():
        # 智能查找：尝试匹配任何 exe 文件
        candidates = list(PROJECT_ROOT.glob(f'dist/*{ext}'))
        if candidates:
            src = candidates[0]
            log(f'⚠️ 使用替代文件: {src.name}', 'WARNING')
        else:
            log(f'❌ 未找到构建产物: {src}', 'ERROR')
            log(f'   请先运行: python build.py {platform}', 'ERROR')
            return
    
    shutil.copy2(src, release_subdir / info['exe_name'])
    log(f'  主程序: {info["exe_name"]} ({src.stat().st_size/1e6:.1f} MB)')

    # Redis
    redis_dst = release_subdir / info['redis_dest']
    if info['redis_src'].exists():
        shutil.copy2(info['redis_src'], redis_dst)
        if platform == 'linux': os.chmod(redis_dst, 0o755)
        log(f'  Redis: {info["redis_dest"]}')
    else: log(f'  ⚠️ Redis 未找到', 'WARNING')

    # 配置文件（优先级：config/.env > smarttable-backend/.env.example）
    config_dir = release_subdir / 'config'; config_dir.mkdir(exist_ok=True)

    # 1. 优先查找用户自定义配置（config/.env）
    user_env = PROJECT_ROOT / 'config' / '.env'
    if user_env.exists():
        shutil.copy2(user_env, config_dir / '.env')
        log(f'  Config: config/.env (用户配置)')
    else:
        # 2. 回退到示例配置
        env_src = BACKEND_DIR / '.env.example'
        if env_src.exists():
            shutil.copy2(env_src, config_dir / '.env')
            log(f'  Config: .env.example (默认模板)')
        else:
            log(f'  ⚠️ 未找到配置文件', 'WARNING')

    # 脚本
    if platform == 'windows':
        _create_windows_scripts(release_subdir)
    else:
        _create_linux_scripts(release_subdir)

    # README
    _create_readme(release_subdir, platform)

    # 数据库迁移脚本（启动时自动升级需要；--skip-migrations 可跳过）
    if not skip_migrations:
        migrations_src = BACKEND_DIR / 'migrations'
        if migrations_src.exists():
            migrations_dst = release_subdir / 'migrations'
            if migrations_dst.exists():
                shutil.rmtree(migrations_dst)
            # ignore 过滤本地调试产物：compileall 预热生成的 __pycache__/、
            # 调试日志 logs/*.log、测试数据库 *.db、无关文档 .md/.txt
            shutil.copytree(
                migrations_src, migrations_dst,
                ignore=shutil.ignore_patterns(
                    '__pycache__', '*.py[cod]', '*.log', 'logs',
                    '*.db', '*.sqlite', '*.sqlite3', '*.md', '*.txt',
                ),
            )
            log(f'  Migrations: {migrations_src.relative_to(PROJECT_ROOT)}')
        else:
            log(f'  ⚠️ 未找到数据库迁移目录', 'WARNING')
    else:
        log(f'  ⏭ 跳过 Migrations（--skip-migrations）', 'INFO')

    # 目录
    for d in ['data', 'uploads', 'logs']:
        (release_subdir / d).mkdir(exist_ok=True); (release_subdir / d / '.gitkeep').write_text('')

    log(f'✅ 发布包就绪: {release_subdir}', 'SUCCESS')


def _create_windows_scripts(d):
    (d / 'start.bat').write_text('''@echo off
chcp 65001 >nul
title {name} Server v{ver}
echo ============================================
echo   {name} v{ver}
echo   --                                     
echo   GitHub（主仓库）：https://github.com/ldbinac/smart_table
echo   Gitee国内镜像）：https://gitee.com/binac/smart_table
echo   微信公众号：程序员吕洞宾
echo   CSDN：程序员吕洞宾 
echo   稀土掘金：程序员吕洞宾 
echo   知乎：程序员吕洞宾 
echo   邮箱：ldengbin@126.com                                 
echo ============================================
tasklist /FI "IMAGENAME eq redis-server.exe" 2>NUL | find /I /N "redis-server">NUL
if "%ERRORLEVEL%"=="0" (echo [Redis] 已运行) else (start /B "" "%~dp0redis-server.exe" --port 6379 >nul 2>&1 & timeout /t 2 >nul)
echo.
echo [SmartTable] 启动中（首次启动将自动初始化/升级数据库）...
echo [SmartTable] 按 Ctrl+C 停止
echo.
"%~dp0SmartTable.exe"
:loop
timeout /t 3600 >nul & goto loop
'''.format(ver=VERSION, name=PRODUCT_NAME), encoding='utf-8')

    (d / 'stop.bat').write_text('''@echo off
echo 停止 SmartTable...
taskkill /F /IM SmartTable.exe >nul 2>&1
taskkill /F /IM redis-server.exe >nul 2>&1
echo ✓ 已停止 & pause''', encoding='utf-8')


def _create_linux_scripts(d):
    s = '''#!/bin/bash
echo "SmartTable v{ver}"
cd "$(dirname "$0")"
if ! pgrep -x redis-server >/dev/null; then
    ./redis-server --port 6379 --daemonize yes 2>/dev/null && echo "[Redis] ✓" || echo "[Redis] ⚠️"
fi
echo "启动中（首次启动将自动初始化/升级数据库）..."
./smarttable &
PID=$!
cleanup() {{ kill $PID 2>/dev/null; pkill -x redis-server 2>/dev/null; exit 0; }}
trap cleanup SIGINT SIGTERM
wait $PID
'''.format(ver=VERSION)
    sh = d / 'start.sh'
    sh.write_text(s, encoding='utf-8'); os.chmod(sh, 0o755)

    (d / 'stop.sh').write_text('#!/bin/bash\npkill -f smarttable; pkill -x redis-server; echo ✓ 已停止\n', encoding='utf-8')


def _create_readme(d, platform):
    plat = PLATFORMS[platform]['display_name'].upper()
    exe = 'SmartTable.exe' if platform == 'windows' else './smarttable'
    (d / 'README.md').write_text(f'''# SmartTable v{VERSION} 运行说明

> 平台: {plat} (x86_64) | 更新日期: {datetime.now().strftime("%Y-%m-%d")}

## 快速开始

1. 解压到目标目录（保持文件夹结构完整）
2. 编辑 `config/.env`，**修改 SECRET_KEY 和 JWT_SECRET_KEY**
3. {"双击 start.bat" if platform == "windows" else "运行 chmod +x start.sh && ./start.sh"}
4. 浏览器打开 http://localhost:5000

## 首次运行：创建管理员

{"SmartTable.exe create-admin admin@ex.com pass123 Admin" if platform == "windows" else "./smarttable create-admin admin@ex.com pass123 Admin"}
或直接使用系统默认的生成的管理员账号：
自动创建的默认管理员账号请关注微信公众号后回复“SmartTable”关键词获取



## 版本升级

直接解压新版覆盖旧版即可，`start.bat` / `start.sh` 会在启动前自动检查并运行数据库迁移。
升级前建议备份 `data/`、`uploads/`、`config/.env` 三个目录/文件。

## 常见问题

- 端口被占用: 修改 .env 的 FLASK_PORT
- Redis 启动失败: 可忽略，核心功能正常
- 杀毒软件误报: 添加信任区域
- 数据库切换: 修改 .env 的 DATABASE_URL
- 如何开启协同编辑：修改 .env的ENABLE_REALTIME=True，并同步配置对应的CORS_ORIGINS值

## 技术支持

| 平台 | 账号 / 地址 |
|------|------------|
| 🌐 **GitHub**（主仓库） | [https://github.com/ldbinac/smart_table](https://github.com/ldbinac/smart_table) |
| 🇨🇳 **Gitee**（国内镜像） | [https://gitee.com/binac/smart_table](https://gitee.com/binac/smart_table) |
| 💬 **微信公众号** | 程序员吕洞宾 |
| 💻 **CSDN** | 程序员吕洞宾 |
| ⛏ **稀土掘金** | 程序员吕洞宾 |
| 📝 **知乎** | 程序员吕洞宾 |
| 📮 **邮箱** | ldengbin@126.com |

关注不迷路，版本持续迭代中～

查看控制台输出和 logs/ 目录下的日志文件。
''', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=f'SmartTable v{VERSION} 构建工具')
    parser.add_argument('platform', choices=['windows', 'linux', 'all'])
    parser.add_argument('--skip-frontend', action='store_true',
                        help='跳过前端构建，使用已有 smart-table/dist')
    parser.add_argument('--skip-encrypt', action='store_true',
                        help='跳过 PyArmor 加密（调试用；PyInstaller 从源码直接构建）')
    parser.add_argument('--clean-only', action='store_true',
                        help='仅清理产物后退出')
    parser.add_argument('--skip-migrations', action='store_true',
                        help='跳过 migrations 目录打包（release/ 中不含数据库迁移脚本）')
    args = parser.parse_args()

    print(f'\n{"="*70}\n  SmartTable v{VERSION} 跨平台打包工具\n  {datetime.now()}\n{"="*70}\n')

    if args.clean_only: clean_build_artifacts(); return

    check_prerequisites(skip_frontend=args.skip_frontend)
    clean_build_artifacts(skip_frontend=args.skip_frontend)

    # 自动生成 Windows 版本信息文件（用于 EXE 属性设置）
    if platform.system() == 'Windows' or args.platform in ['windows', 'all']:
        generate_version_info()

    platforms = ['windows', 'linux'] if args.platform == 'all' else [args.platform]

    # 同步版本号到 package.json（保持前后端一致）
    sync_package_json()

    # 同步版本号到前端反馈模块（问题反馈自动携带的版本号）
    sync_feedback_version()

    # 前端构建逻辑
    need_frontend = not args.skip_frontend and not DIST_DIR.exists()
    if need_frontend:
        try:
            build_frontend()
        except Exception as e:
            log(f'⚠️ 前端构建失败: {e}', 'WARNING')
            log('提示: 如果已有 dist/ 目录，可使用 --skip-frontend 参数', 'INFO')
            if not DIST_DIR.exists():
                log('❌ 缺少前端构建产物，无法继续', 'ERROR')
                sys.exit(1)
    elif DIST_DIR.exists():
        log(f'✓ 使用已有的前端构建产物: {DIST_DIR}', 'SUCCESS')
    else:
        log('⚠️ 跳过前端构建（--skip-frontend）', 'WARNING')

    # 清理后端残留 pyc 并重新编译预热（在 PyInstaller 打包前做，避免旧缓存混入）
    clean_and_recompile_backend_pyc()

    # PyArmor 加密（默认开启；--skip-encrypt 可跳过）
    if not args.skip_encrypt:
        encrypt_backend()
    else:
        log('⚠️ 跳过 PyArmor 加密（--skip-encrypt），将从源码直接构建', 'WARNING')

    for p in platforms:
        print(); build_backend(p); prepare_release_package(p, skip_migrations=args.skip_migrations)

    print(f'\n{"="*70}\n  ✅ 所有任务完成！\n{"="*70}')
    print(f'\n发布包: {RELEASE_DIR}')
    for p in platforms: print(f'  • {p.upper()}: {RELEASE_DIR / PLATFORMS[p]["display_name"]}')
    print(f'\n总耗时: {time.time()-globals().setdefault("_t", time.time()):.1f}s\n')


if __name__ == '__main__':
    globals()['_t'] = time.time()
    main()
