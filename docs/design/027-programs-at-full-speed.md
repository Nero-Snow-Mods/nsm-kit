# 27. Programs at full speed, one count of steps (#84)

**Measured.** The same first install took 264 s from a command line and 833 s started by a double-click. Windows 11
puts a program with no visible window in efficiency mode (EcoQoS: slow cores, low clocks) when it was started from
Explorer. Our own processes asked out of it (`launch.full_speed`), but the setting isn't inherited: every program a step
started (a .NET reader, an encoder) was held back.

**Decided.**
- Who starts a program takes it out: `launch.programs_we_start` wraps `subprocess.Popen`, so a third party's program is
  covered as ours is. It asks for normal handling (`SetProcessInformation`), no more: no raised priority, no power plan.
- With no console of our own, a program gets none (`DETACHED_PROCESS`) rather than a hidden one (`CREATE_NO_WINDOW`).
  Windows starts a `conhost.exe` for each hidden one, itself in efficiency mode: 20 small programs at once took 11 ms a
  start that way and 1.2 ms without. Flags the caller gives are kept: a program that starts console programs of its own
  needs the hidden one.
- The count of steps is the engine's (`meter`), on every event, and the window only shows it. The total is what the run
  planned; a step that runs again counts once; what a finished unit planned counts as done.

**Rejected.** Raising the priority of the build (it takes the CPU from what the player does meanwhile). Asking the player
to change a Windows setting. Counting in the window (it saw only the parts running then, so the count fell).
