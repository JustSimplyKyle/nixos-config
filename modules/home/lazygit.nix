# Lazygit is a simple terminal UI for git commands.
{ config, lib, pkgs, ... }:
let
  # accent = "#${config.lib.stylix.colors.base0D}";
  # muted = "#${config.lib.stylix.colors.base03}";

  # Colemak keys for delta's pager (less): hjkl -> hnei, like helix.
  # Displaced "n" (next search) goes to k, its QWERTY location; H stays help.
  deltaLesskey = pkgs.writeText "delta-lesskey" ''
    #command
    h left-scroll
    n forw-line
    e back-line
    i right-scroll
    k repeat-search
    K reverse-search
    j noaction
  '';
in {
  programs.delta = {
    enable = true;
    enableGitIntegration = true;
    options.pager = "less -FRXK --lesskey-src=${deltaLesskey}";
  };

  programs.lazygit = {
    enable = true;
    settings = lib.mkForce {
      disableStartupPopups = true;
      notARepository = "skip";
      promptToReturnFromSubprocess = false;
      update.method = "never";
      git = {
        commit.signOff = true;
        parseEmoji = true;
        diffRenderers = [
          {
            colorArg = "always";
            command = "delta --paging=never";
          }
        ];
      };
      gui = {
        # theme = {
        #   activeBorderColor = [ accent "bold" ];
        #   inactiveBorderColor = [ muted ];
        # };
        showListFooter = false;
        showRandomTip = false;
        showCommandLog = false;
        showBottomLine = false;
        nerdFontsVersion = "3";
      };
    };
  };
}
