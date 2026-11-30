--!nonstrict
-- Bar widget replacing v4's NoctaliaPerformance toggle (wired to auto-cpufreq).

local active = noctalia.state.get("enabled") == true
local busy = false

local function render()
  barWidget.setGlyph(if active then "flame" else "flame-off")
  barWidget.setText("")
  barWidget.setGlyphColor(if active then "primary" else "on_surface")
  barWidget.setTooltip(if active then "Performance Mode: On (click to reset)" else "Performance Mode: Auto (click for performance)")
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
  local nextState = not active
  local cmd = if nextState
    then "sudo -n /run/current-system/sw/bin/auto-cpufreq --force=performance"
    else "sudo -n /run/current-system/sw/bin/auto-cpufreq --force=reset"

  noctalia.runAsync(cmd, function(result)
    busy = false
    if result.exitCode == 0 then
      active = nextState
      noctalia.state.set("enabled", active)
      render()
      noctalia.notify("Performance Mode", if active then "Forced performance governor." else "Reset auto-cpufreq to automatic.")
    else
      noctalia.notifyError("Performance Mode", "Failed to toggle auto-cpufreq.")
    end
  end)
end
