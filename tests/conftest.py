import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 运行副本 rules/ 不入库，缺失时从内置基线释放，保证干净环境可直接运行测试
_rules_dir = ROOT / "rules"
if not _rules_dir.is_dir() or not any(_rules_dir.iterdir()):
    _defaults = ROOT / "defaults" / "rules"
    if _defaults.is_dir():
        shutil.copytree(_defaults, _rules_dir, dirs_exist_ok=True)
