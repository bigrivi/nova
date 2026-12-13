# Code Execution

## `code_run`

Execute Python code inline. Nova spawns a subprocess, runs the code, and returns
stdout and stderr.

```text
Calculate the first 20 Fibonacci numbers using Python
```

The code is displayed with Python syntax highlighting in the frontend.

## Custom Packages

`code_run` installs nothing on demand and does not put a Nova-owned directory on
`sys.path`. Install packages the normal way for the interpreter Nova runs
(`uv add`, `pip install`, or the shell tool), and the snippet sees them.

## Desktop Builds

In PyInstaller-packaged desktop builds, `code_run` uses the host system's Python
rather than the bundled interpreter.
