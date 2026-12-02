{
  lib,
  pkgs,
  ...
}:
{
  home.packages = [
    pkgs.vesktop
  ];

  home.sessionVariables.NIXOS_OZONE_WL = "1";
  home.sessionVariables.PROTON_DISCORD_BRIDGE = "1";
}
