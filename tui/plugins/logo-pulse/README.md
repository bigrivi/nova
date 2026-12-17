# Nova TUI logo pulse plugin

Press and hold a solid cell of the home-screen wordmark to charge it
(neighbouring cells gather energy), release to send a pulse wave across
the letters with a short afterglow. Holding for `charge_ms` bursts
automatically; quick successive releases stack a combo up to level 3.
Dragging off the logo or losing window focus releases immediately.
Resting, the mark looks exactly like the stock Nova logo.

## Enable

Add this plugin to the `plugin` array in `$NOVA_HOME/tui.json`
(usually `~/.nova/tui.json`):

```json
{
  "plugin": [
    ["./plugins/logo-pulse/index.tsx", { "sound": false, "charge_ms": 3000 }]
  ]
}
```

Relative plugin paths are resolved against the TUI package root
(the directory containing `package.json` / `src/index.tsx`), so the
example above expects this folder at `<tui-package-root>/plugins/logo-pulse/`.
Use an absolute path to load it from anywhere else, e.g.
`"/Users/you/nova/tui/plugins/logo-pulse/index.tsx"`.

Restart the TUI after editing `tui.json`.

## Options

All options are optional; unknown or malformed values fall back to the
defaults below, numbers are clamped.

| Option     | Type    | Default | Range / notes                     |
| ---------- | ------- | ------- | --------------------------------- |
| `sound`    | boolean | `false` | Charge/pulse sound effects        |
| `volume`   | number  | `0.3`   | `0..1`, clamped                   |
| `charge_ms` | number | `3000`  | Hold time to burst, `91..30000` (rounded) |
| `idle`     | boolean | `false` | Slow shimmer sweeping the mark while resting |
| `enhanced` | boolean | `true`  | Multi-stop colour gradient vs. simple two-stop |

Sound needs one of `ffplay`, `mpv`, `play`, `afplay` or `aplay` on
`PATH`. Tiny WAVs are generated at runtime; with no player available
the plugin simply stays silent.

## Timers

With `idle: false` (the default) a resting logo runs **no timer at
all**: the frame interval only exists while a press is held or a
released wave is still glowing. `idle: true` is the only resting
state that keeps a timer (the 4600 ms shimmer sweep).

## Disable / uninstall

- Disable: remove the `logo-pulse` entry from the `plugin` array in
  `$NOVA_HOME/tui.json` and restart the TUI. The stock logo returns.
- Uninstall: delete the `plugins/logo-pulse/` directory. Temporary
  sound files (`nova-logo-pulse-*.wav` in the OS temp dir) are
  removed on plugin dispose.
