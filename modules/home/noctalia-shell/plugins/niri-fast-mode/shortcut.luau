--!nonstrict
-- Control-center shortcut tile for toggling Niri fast mode.

local fastModeEnabled = false
local busy = false

local function render()
  shortcut.setLabel("Fast Mode")
  shortcut.setIcon("rocket", "rocket-off")
  shortcut.setActive(fastModeEnabled)
  shortcut.setEnabled(not busy)
end

local function refreshStatus()
  noctalia.runAsync("niri-fast-mode status", function(result)
    fastModeEnabled = (result.exitCode == 0)
    busy = false
    render()
  end)
end

render()
refreshStatus()

function onClick()
  if busy then
    return
  end
  busy = true
  render()
  noctalia.runAsync("niri-fast-mode toggle", function(_result)
    refreshStatus()
  end)
end
