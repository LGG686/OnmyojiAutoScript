# PyCharm 资源预览

当前安装包适用于 PyCharm 2026.2（构建号 262）。

在 PyCharm 中打开 **Settings → Plugins → ⚙ → Install Plugin from Disk**，选择 `build/onmyoji-assets-0.1.0.zip`。安装后用 PyCharm 打开 OnmyojiAutoScript 的项目根目录。

在 **Settings → Editor → Onmyoji Assets** 可分别开启快速文档预览和内嵌提示。快速文档默认开启，内嵌提示默认关闭。如果要鼠标停留时自动弹出，请在 **Editor → Code Editing → Quick Documentation** 启用 **Show quick documentation on hover**。也可以将光标放在资源名上，按 `Ctrl+Q`。

插件支持 `assets.py` 生成的六种规则。悬停时显示构造参数，图片带文件名和预览，图片列表最多预览前三项。内嵌提示紧跟每个资源名，图片显示小缩略图，滑动显示方向，其他规则显示类型。滑动箭头表示从起始区域中心到结束区域中心的八方向，两个中心相同时显示圆点。

## 重新构建

在 Windows 上从项目根目录运行，替换成本机的 PyCharm 安装路径。

```powershell
./dev_tools/pycharm-assets/build.ps1 -PyCharmPath 'D:\ProgramFiles\JetBrains\PyCharm 2026.2.3'
```

脚本默认使用 PyCharm 自带的 Java 编译器。如果安装包中没有 `jbr/bin/javac.exe`，可用 `-JdkPath` 指定本地 JDK 25。脚本会用目标 PyCharm 的安装包加载器校验插件描述文件，校验通过后才更新本目录 `build` 下的 ZIP。
