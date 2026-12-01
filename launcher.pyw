"""双击入口：打开 GymFlow 控制台窗口（不弹黑框）。

用 pythonw 运行这个文件即可。启动脚本「启动.bat」就是干这个的。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gymflow.gui import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
