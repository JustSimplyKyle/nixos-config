--!nonstrict
-- Control-center shortcut tile for auto-cpufreq performance mode.

local active = noctalia.state.get("enabled") == true
local busy = false

local function render()
  shortcut.setLabel("Performance")
  shortcut.setIcon("flame", "flame-off")
  shortcut.setActive(active)
  shortcut.setEnabled(not busy)
end

noctalia.state.watch("enabled", function(value)
  active = (value == true)
  render()
end)

render()

function onClick()
  if busy then
    return
  end
  busy = true
  render()
  local nextState = not active
  local cmd = if nextState
    then "sudo -n /run/current-system/sw/bin/auto-cpufreq --force=performance"
    else "sudo -n /run/current-system/sw/bin/auto-cpufreq --force=reset"

  noctalia.runAsync(cmd, function(result)
    busy = false
    if result.exitCode == 0 then
      active = nextState
      noctalia.state.set("enabled", active)
      noctalia.notify("Performance Mode", if active then "Forced performance governor." else "Reset auto-cpufreq to automatic.")
    else
      noctalia.notifyError("Performance Mode", "Failed to toggle auto-cpufreq.")
    end
    render()
  end)
end
