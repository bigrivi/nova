# 代码执行

## `code_run`

行内执行 Python 代码。Nova 起一个子进程跑这段代码，返回 stdout 和 stderr。

```text
Calculate the first 20 Fibonacci numbers using Python
```

在前端里，这段代码会带 Python 语法高亮显示。

## 自定义包

`code_run` 不会按需安装任何包，也不会把 Nova 私有的目录塞进 `sys.path`。按常规方式给 Nova
所用的解释器装包即可（`uv add`、`pip install`，或用 shell 工具），代码片段就能 import 到。

## 桌面构建

在 PyInstaller 打包的桌面版本里，`code_run` 用的是宿主机器的 Python，而不是打包进去的
解释器。
