{
  config,
  inputs,
  lib,
  pkgs,
  ...
}:

let
  inherit (config.programs.nhx.availablePlugins) buildHelixPluginWithNative;

  # Colemak keymap for forest (hjkl -> hnei; displaced keys at their QWERTY locations)
  forestColemakKeys = {
    down = "n";
    up = "e";
    enter = "i";
    back = "h";
    create = "k"; # was n (QWERTY n location)
    toggle-git-ignored = "u"; # was i (QWERTY i location)
  };
in
{
  imports = [
    inputs.nhx.homeManagerModules.default
  ];

  home.packages = with pkgs; [
    cmake-language-server
    jsonnet-language-server
    luaformatter
    lua-language-server
    marksman
    taplo
    nil
    nixd
    nixfmt-rfc-style
    jq-lsp
    tinymist
    vscode-langservers-extracted
    bash-language-server
    awk-language-server
    vscode-extensions.llvm-vs-code-extensions.vscode-clangd
    clang-tools
    docker-compose-language-service
    docker-compose
    docker-language-server
    typescript-language-server
    rust-analyzer
  ];

  programs.nhx = {
    enable = true;
    package = null;
    steel = {
      enable = true;
      lsp.enable = true;
    };

    plugins = {
      # Sidebar file explorer tree (:forest-open, bound to Space e)
      forest = {
        enable = true;
        package = config.programs.nhx.availablePlugins.forest.overrideAttrs (old: {
          patches = (old.patches or [ ]) ++ [ ./forest-cjk-width.patch ];
        });
        extra = "(forest-set-keybinds! (hash ${
          lib.concatStringsSep " " (lib.mapAttrsToList (k: v: "'${k} \"${v}\"") forestColemakKeys)
        }))";
      };

      # Buffer-based file manager (like oil.nvim)
      oil.enable = true;

      # Register history picker for yanks, commands, and searches
      previously = {
        enable = true;
        requirePath = "previously.hx/previously.scm";
      };

      # On-screen overlay showing pressed keys
      show-keys = {
        enable = true;
        requirePath = "showkeys/showkeys.scm";
      };

      # Configurable statusline (native Helix bufferline kept enabled)
      moka = {
        enable = true;
        config = {
          sections = [
            {
              align = "left";
              segments = [
                { kind = "mode"; }
                { kind = "file"; }
              ];
            }
            {
              align = "right";
              segments = [
                { kind = "lsp"; }
                { kind = "git-branch"; }
                { kind = "position"; }
              ];
            }
          ];
          bufferline.enable = false;
        };
      };

      # Embedded terminal emulator inside Helix
      steel-pty = {
        enable = true;
        requirePath = "steel-pty/term.scm";
        extra = ''(set-default-shell! "zsh")'';
      };

      # Structural S-expression editing for Lisp/Scheme (Space > / Space <)
      paredit = {
        enable = true;
        requirePath = "paredit.hx/paredit.scm";
      };

      # Startup splash screen when launching Helix with no file arguments
      splash-hx = {
        enable = true;
        requirePath = "splash-hx/splash.scm";
        extra = ''
          (when (= (length (command-line)) 1)
            (show-splash))
        '';
      };

      # WakaTime/Hackatime coding activity tracker via wakatime-cli (Xerxes-2/wakatime.hx)
      wakatime.enable = true;
    }
    // lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
      # Auto-switches fcitx5 to English outside insert mode and restores IM on insert/focus
      helix-fcitx-focus = {
        enable = true;
        requirePath = "helix-fcitx-focus/cogs/fcitx-focus.scm";
        package = buildHelixPluginWithNative {
          pname = "helix-fcitx-focus";
          version = "0-unstable-2026-11-04";
          src = pkgs.fetchFromGitHub {
            owner = "mtul0729";
            repo = "helix-fcitx-focus";
            rev = "d27d781a2fb7595b81beff6153a9144f13025b8a";
            hash = "sha256-BHu3F3exOK/+2VJFmtsSBuaC4ZzYv+CgFQCsnlvj/WA=";
          };
          cargoHash = "sha256-442To9cGX9vg9hpJyhFDlpsvblTxP+ZAAVgbOQInkUA=";
          doCheck = false;
        };
      };

      # Discord Rich Presence showing active file/project in Helix
      helix-discord-rpc = {
        enable = true;
        requirePath = "helix-discord-rpc/init.scm";
        extra = "(discord-rpc-connect)";
        package = buildHelixPluginWithNative {
          pname = "helix-discord-rpc";
          version = "0-unstable-2026-11-22";
          src = pkgs.fetchFromGitHub {
            owner = "norinorin";
            repo = "helix-discord-rpc";
            rev = "3eb9bc86428041f2d44dc98edbe7f70e9a2fe041";
            hash = "sha256-ksr6CFj234C1vXEELx1SkPSGQK3gUDmH2ZB/tA04814=";
          };
          cargoHash = "sha256-lOy/brbnV0tQzR2EPz6n3qCaiN60xjYMAmvX0kf3fdc=";
          doCheck = false;
        };
      };
    };
  };

  # nhx emits an unprefixed `(require "helix/commands.scm")` in init.scm, which
  # puts every built-in typable command into Steel's top-level scope and causes
  # steelix to shadow Helix's command-line parser (breaking quoting, raw_after,
  # and %{...}/%sh{...} expansions in keybindings like C-n and Space o).
  home.file.".config/helix/init.scm".text = lib.mkForce (
    builtins.replaceStrings
      [ ''(require "helix/commands.scm")'' ]
      [ ''(require (prefix-in helix. "helix/commands.scm"))'' ]
      ((import "${inputs.nhx}/modules/init-scm.nix" { inherit lib; }).render config.programs.nhx)
  );

  programs.helix = {
    enable = true;
    package = pkgs.steelix;
    extraPackages = with pkgs; [
      steel
      steel-language-server
    ];

    languages = {
      language-server = {
        nil = {
          command = "nil";
        };
        lua = {
          command = "lua-language-server";
        };
        json = {
          command = "vscode-json-languageserver";
        };
        markdown = {
          command = "marksman";
        };

        tinymist = {
          command = "tinymist";
          config = {
            # remember which main file a dependency (e.g. a theme) belongs to,
            # so goto-definition doesn't switch the preview away from it
            projectResolution = "lockDatabase";
            preview.background.enabled = true;
            formatterMode = "typstyle";
            lint.enabled = true;
            preview.background.args = [
              "--data-plane-host=127.0.0.1:23635"
              "--invert-colors=never"
              "--open"
            ];
          };
        };

        rust-analyzer.config = {
          procMacro = true;
          cargo = {
            loadOutDirsFromCheck = true;
            allFeatures = true;
          };
          check = {
            command = "clippy";
            extraArgs = [
              "--"
              "-W"
              "clippy::pedantic"
              "-W"
              "clippy::nursery"
              "-A"
              "clippy::default_trait_access"
              "-A"
              "clippy::ptr_as_ptr"
              "-A"
              "clippy::wildcard_imports"
              "-A"
              "clippy::cast-precision-loss"
              "-A"
              "clippy::module_name_repetitions"
              "-W"
              "clippy::unwrap-used"
              "-W"
              "clippy::rc-buffer"
              "-W"
              "clippy::get_unwrap"
              "-A"
              "clippy::explicit_deref_methods"
            ];
          };
        };
      };

      language = [
        {
          name = "markdown";
          language-servers = [ "marksman" ];
        }
        {
          name = "rust";
          language-servers = [ "rust-analyzer" ];
        }
        {
          name = "nix";
          language-servers = [ "nil" ];
          formatter = {
            command = "nixfmt";
          };
          auto-format = true;
        }
        {
          name = "typst";
          language-servers = [ "tinymist" ];
        }
        {
          name = "c";
          indent = {
            tab-width = 4;
            unit = "    ";
          };
        }
      ];
    };

    settings = {
      theme = "fleet_dark";

      editor = {
        scrolloff = 10;
        bufferline = "multiple";

        line-number = "relative";
        color-modes = true;
        cursorline = true;
        true-color = true;
        idle-timeout = 0;
        completion-replace = true;

        inline-diagnostics = {
          cursor-line = "hint";
          other-lines = "error";
        };

        soft-wrap.enable = true;

        terminal = {
          command = "footclient";
          args = [
            "sh"
            "-c"
          ];
        };

        cursor-shape = {
          insert = "bar";
          normal = "block";
          select = "block";
        };

        lsp = {
          display-inlay-hints = true;
          display-messages = true;
        };

        indent-guides.render = true;
      };

      # Colemak: only direction keys move (hjkl -> hnei), everything else keeps
      # Helix's default (mnemonic) binding. Keys displaced by the remap go to the
      # key at their QWERTY location where possible. Unlisted keys are defaults.
      keys =
        let
          paredit = dir: {
            s = ":slurp-${dir}";
            b = ":barf-${dir}";
            e = ":drag-element-${dir}";
            f = ":drag-form-${dir}";
            p = ":drag-pair-${dir}";
            r = ":raise-form";
            R = ":raise-element";
            x = ":splice-form";
            S = ":paredit-split";
            j = ":paredit-join";
          };

          colemak =
            mode:
            let
              ext = if mode == "select" then "extend" else "move";
              find = if mode == "select" then "extend" else "find";
              search = if mode == "select" then "extend_search" else "search";
              window = {
                n = "jump_view_down";
                e = "jump_view_up";
                i = "jump_view_right";
                N = "swap_view_down";
                E = "swap_view_up";
                I = "swap_view_right";
                # displaced "new split" submenu (was C-w n)
                k = {
                  s = "hsplit_new";
                  v = "vsplit_new";
                };
                # unbind QWERTY leftovers so the help popup has no duplicates
                j = "no_op";
                l = "no_op";
                J = "no_op";
                K = "no_op";
                L = "no_op";
              };
              view = {
                n = "scroll_down";
                e = "scroll_up";
                # displaced search (was z n / z N)
                k = "search_next";
                K = "search_prev";
                j = "no_op";
                N = "no_op";
              };
            in
            {
              # hjkl -> hnei
              n = "${ext}_visual_line_down";
              e = "${ext}_visual_line_up";
              i = "${ext}_char_right";

              # displaced keys, placed at their QWERTY location
              u = "insert_mode"; # was i
              U = "insert_at_line_start"; # was I
              I = "no_op";
              f = "${ext}_next_word_end"; # was e
              F = "${ext}_next_long_word_end"; # was E
              k = "${search}_next"; # was n
              K = "${search}_prev"; # was N

              # keys displaced by the above
              l = "undo"; # was u
              L = "redo"; # was U
              j = "${find}_next_char"; # was f
              J = "${find}_prev_char"; # was F
              N = "join_selections"; # was J
              E = "keep_selections"; # was K

              g = {
                i = "goto_line_end"; # was g l
                l = "goto_implementation"; # was g i
              };
              C-w = window;
              " ".w = window;
              z = view;
              Z = view;
            };
        in
        {
          normal = colemak "normal" // {
            C-n = '':! echo -e "\e]52;;$(echo %{buffer_name} | base64)\007" > /dev/tty'';
            " " = (colemak "normal")." " // {
              # pin current file as main + open an extra preview on a random port
              o = [
                '':lsp-workspace-command tinymist.pinMain "%sh{realpath %{buffer_name}}"''
                '':lsp-workspace-command tinymist.doStartPreview ["--data-plane-host=127.0.0.1:0", "--invert-colors=never", "--open"]''
              ];
              # Steel plugin launchers & paredit
              e = ":forest-open";
              "'" = ":previously";
              ">" = paredit "forward";
              "<" = paredit "backward";
            };
            C-h = "goto_previous_buffer";
            C-l = "goto_next_buffer";
          };
          select = colemak "select" // {
            " " = (colemak "select")." " // {
              "'" = ":previously";
              ">" = paredit "forward";
              "<" = paredit "backward";
            };
          };
        };
    };
  };
}
