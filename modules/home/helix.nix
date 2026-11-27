{ pkgs, ... }:

let
  withWakatime = map (
    lang:
    lang
    // {
      language-servers = (lang.language-servers or [ ]) ++ [ "wakatime" ];
    }
  );

  managedLanguages =
    withWakatime [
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
    ]
    ++ [ ];

in
{
  home.packages = with pkgs; [
    helix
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

  programs.helix = {
    enable = true;

    languages = {
      language-server = {
        wakatime = {
          command = "wakatime-ls";
        };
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
            formatterMode = "typestyle";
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

      language = managedLanguages ++ [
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
            };
          };
          select = colemak "select";
        };
    };
  };
}
