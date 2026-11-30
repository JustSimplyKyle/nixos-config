{
  config,
  lib,
  pkgs,
  host,
  ...
}:
let
  variables = import ../../../hosts/${host}/variables.nix;
  barChoice = variables.barChoice or "waybar";
  enableNoctalia = barChoice == "noctalia";
  wallpapersPkg = pkgs.fetchzip {
    url = "https://files.simplykyle.eu.org/raw/wallpapers.zip";
    hash = "sha256-OjrxBVPZzj1jfdQ2877YSLlFtI9FRMUHhq+MWBmN5RM=";
  };
in
{
  config = lib.mkIf enableNoctalia {
    programs.waybar.enable = lib.mkForce false;

    home.file.".config/noctalia/wallpapers".source = wallpapersPkg;

    # Local Noctalia v5 Luau plugins (discovered automatically via the built-in local source)
    xdg.dataFile."noctalia/plugins/niri-fast-mode".source = ./plugins/niri-fast-mode;
    xdg.dataFile."noctalia/plugins/performance-mode".source = ./plugins/performance-mode;

    programs.noctalia = {
      enable = true;
      package = pkgs.noctalia;
      checkConfig = true;

      settings = {
        accessibility = {
          ui_scale = 1.2;
          font_scale = 1.0;
          high_contrast = false;
        };

        shell = {
          lang = "en";
          font_family = "DejaVu Sans Mono";
          corner_radius_scale = 0.5;
          card_borders = false;
          telemetry_enabled = false;
          setup_wizard_enabled = false;
          settings_show_advanced = true;
          settings_window_translucent = true;
          avatar_path = "${../fastfetch/blackdontrans.png}";
          circular_avatar = true;
          clipboard_enabled = true;
          clipboard_auto_paste = "off";

          animation = {
            enabled = true;
            speed = 1.0;
          };

          shadow = {
            direction = "down_right";
            alpha = 0.55;
          };

          screen_corners = {
            enabled = false;
          };

          # Keep all shell panels as Wayland layer-shell overlays/attached surfaces
          panel = {
            transparency_mode = "glass";
            borders = false;
            shadow = true;
            floating_layer = "overlay";
            launcher_placement = "floating";
            launcher_position = "center";
            clipboard_placement = "floating";
            clipboard_position = "center";
            control_center_placement = "floating";
            control_center_position = "center";
            wallpaper_placement = "attached";
            session_placement = "floating";
            session_position = "center";
          };

          launcher = {
            colorize_icons = false;
            categories = true;
            sort_by_usage = true;
            track_usage = true;
            ignore_mouse = false;
            app_grid = false;
            pinned = [ ];
            auto_paste = "off";
            providers = {
              session = {
                prefix = "session";
                global = true;
              };
              windows = {
                prefix = "win";
              };
            };
          };

          mpris = {
            blacklist = [ ];
          };

          session = {
            grid = true;
            grid_columns = 3;
            show_shortcuts = true;
            actions = [
              {
                action = "lock";
                enabled = true;
                shortcut = "1";
                countdown_seconds = 10;
              }
              {
                action = "suspend";
                enabled = true;
                shortcut = "2";
                countdown_seconds = 10;
              }
              {
                action = "command";
                label = "Hibernate";
                glyph = "moon";
                command = "systemctl hibernate";
                enabled = true;
                shortcut = "3";
                countdown_seconds = 10;
              }
              {
                action = "reboot";
                enabled = true;
                shortcut = "4";
                countdown_seconds = 10;
              }
              {
                action = "logout";
                enabled = true;
                shortcut = "5";
                countdown_seconds = 10;
              }
              {
                action = "shutdown";
                enabled = true;
                shortcut = "6";
                countdown_seconds = 10;
                variant = "destructive";
              }
              {
                action = "reboot_uefi";
                enabled = true;
                shortcut = "7";
                countdown_seconds = 10;
              }
            ];
          };
        };

        theme = {
          mode = "dark";
          source = "builtin";
          builtin = "Rosé Pine";
          wallpaper_scheme = "m3-tonal-spot";
          sync_color_scheme = false;

          templates = {
            enable_builtin_templates = false;
            builtin_ids = [ ];
            enable_community_templates = true;
            community_ids = [ "discord" ];
          };
        };

        wallpaper = {
          enabled = true;
          directory = "${config.home.homeDirectory}/Pictures/Wallpapers";
          fill_mode = "crop";
          fill_color = "#000000";
          transition = [ "disc" ];
          transition_duration = 5000;
          edge_smoothness = 0.05;
          sync_transitions = true;

          automation = {
            enabled = false;
            interval_seconds = 300;
            order = "random";
            recursive = false;
          };
        };

        backdrop = {
          enabled = true;
          blur_intensity = 0.4;
          tint_intensity = 0.6;
        };

        bar = {
          order = [ "main" ];
          main = {
            position = "top";
            layer = "auto";
            thickness = 40;
            background_opacity = 1.0;
            compositor_blur = true;
            border_width = 0.0;
            radius = 12;
            margin_ends = 5;
            margin_edge = 5;
            padding = 10;
            widget_spacing = 6;
            scale = 1.0;
            font_scale = 1.0;
            shadow = true;
            auto_hide = false;
            show_on_workspace_switch = true;
            reserve_space = true;
            capsule = true;
            capsule_opacity = 1.0;

            start = [
              "workspaces"
              "active_window"
              "media"
            ];
            center = [ "clock" ];
            end = [
              "tray"
              "group:sysmon"
              "notifications"
              "volume"
              "control-center"
              "battery"
              "performance"
            ];

            capsule_group = [
              {
                id = "sysmon";
                members = [
                  "cpu"
                  "temp"
                  "ram"
                ];
                opacity = 1.0;
                padding = 6.0;
                widget_spacing = 8;
              }
            ];

            dead_zone = {
              actions = {
                right = "panel-toggle control-center";
              };
            };
          };
        };

        widget = {
          clock = {
            format = "{:%-I:%M %p, %b %d}";
            vertical_format = "{:%H\n%M\n%d\n%m}";
            tooltip_format = "{:%H:%M %a, %b %d}";
          };

          workspaces = {
            colorize_icons = false;
            style = "regular";
            show_labels = true;
            label_source = "id";
            max_label_chars = 2;
            labels_only_when_occupied = true;
            hide_when_empty = false;
            focused_color = "primary";
            occupied_color = "secondary";
            empty_color = "secondary";
            font_weight = 700;
          };

          active_window = {
            colorize_icons = false;
            max_length = 300;
            title_scroll = "on_hover";
            display = "icon_and_text";
            show_empty_label = false;
          };

          media = {
            artist_first = true;
            hide_album_art = false;
            max_length = 250;
            title_scroll = "always";
            hide_when_no_media = true;
            hide_when_idle = false;
          };

          tray = {
            colorize_icons = false;
            drawer = true;
            hide_passive = false;
            hidden = [ ];
            pinned = [ ];
          };

          cpu = {
            type = "sysmon";
            stat = "cpu_usage";
            visualization = "none";
            show_value = true;
            show_glyph = true;
          };

          temp = {
            type = "sysmon";
            stat = "cpu_temp";
            visualization = "none";
            show_value = true;
            show_glyph = true;
          };

          ram = {
            type = "sysmon";
            stat = "ram_used";
            visualization = "none";
            show_value = true;
            show_glyph = true;
          };

          notifications = {
            hide_when_no_unread = true;
          };

          volume = {
            device = "output";
            show_glyph = true;
            show_label = true;
            peek = true;
            actions = {
              middle = "exec pwvucontrol || pavucontrol";
            };
          };

          control-center = {
            glyph = "noctalia";
          };

          battery = {
            device = "auto";
            display_mode = "graphic";
            show_label = true;
          };

          performance = {
            type = "black-don-os/performance-mode:bar";
          };
        };

        dock = {
          enabled = true;
          position = "bottom";
          auto_hide = true;
          reserve_space = false;
          layer = "top";
          margin_edge = 8;
          background_opacity = 1.0;
          compositor_blur = true;
          border_width = 0.0;
          shadow = true;
          colorize_icons = true;
          active_monitor_only = true;
          pinned = [ ];
          launcher_position = "none";
          show_dots = false;
        };

        desktop_widgets = {
          enabled = false;
        };

        control_center = {
          show_avatar_border = true;
          calendar = {
            show_events_card = true;
            show_week_numbers = false;
          };
          media = {
            show_visualizer = true;
          };
          shortcuts = [
            { type = "wifi"; }
            { type = "bluetooth"; }
            { type = "wallpaper"; }
            { type = "notification"; }
            { type = "nightlight"; }
            { type = "black-don-os/niri-fast-mode:toggle"; }
          ];
        };

        notification = {
          enable_daemon = true;
          position = "top_right";
          layer = "overlay";
          background_opacity = 0.67;
          border = false;
          keep_dismissed_in_history = false;
        };

        osd = {
          position = "top_right";
          hide_delay_ms = 2000;
          background_opacity = 1.0;
          border = false;
          kinds = {
            volume = true;
            volume_output = true;
            volume_input = true;
            brightness = true;
            keyboard_layout = true;
          };
        };

        lockscreen = {
          enabled = true;
          lock_before_suspend = true;
          blur_intensity = 0.0;
          tint_intensity = 0.0;
        };

        idle = {
          pre_action_fade_seconds = 5.0;
          behavior = {
            screen-off = {
              timeout = 600;
              action = "screen_off";
              enabled = true;
            };
            lock = {
              timeout = 660;
              action = "lock";
              enabled = true;
            };
          };
        };

        location = {
          auto_locate = false;
          address = "Taoyuan, Taiwan";
        };

        weather = {
          enabled = true;
          unit = "celsius";
          effects = true;
        };

        nightlight = {
          enabled = false;
          force = false;
          temperature_day = 6500;
          temperature_night = 4000;
        };

        audio = {
          enable_overdrive = false;
          enable_sounds = false;
          sound_volume = 0.5;
          spectrum_frame_rate = 165;
        };

        bluetooth = {
          connect_when_enabled = true;
        };

        brightness = {
          enable_ddcutil = false;
        };

        system.monitor = {
          enabled = true;
          cpu_poll_seconds = 3.0;
          memory_poll_seconds = 3.0;
          network_poll_seconds = 3.0;
          disk_poll_seconds = 3.0;
          gpu_poll_seconds = 3.0;
          cpu_usage_activity_threshold = 80;
          cpu_usage_critical_threshold = 90;
          cpu_temp_activity_threshold = 80;
          cpu_temp_critical_threshold = 90;
          ram_pct_activity_threshold = 80;
          ram_pct_critical_threshold = 90;
          swap_pct_activity_threshold = 80;
          swap_pct_critical_threshold = 90;
          disk_used_pct_activity_threshold = 80;
          disk_used_pct_critical_threshold = 90;
          gpu_temp_activity_threshold = 80;
          gpu_temp_critical_threshold = 90;
        };

        plugins = {
          enabled = [
            "black-don-os/niri-fast-mode"
            "black-don-os/performance-mode"
          ];
          auto_update = "none";
        };
      };
    };

    home.activation.noctaliaWarning = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      $DRY_RUN_CMD echo ""
      $DRY_RUN_CMD echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
      $DRY_RUN_CMD echo "🌙 Noctalia v5 is ENABLED"
      $DRY_RUN_CMD echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
      $DRY_RUN_CMD echo ""
      $DRY_RUN_CMD echo "⚠️  Waybar has been automatically disabled"
      $DRY_RUN_CMD echo ""
      $DRY_RUN_CMD echo "📝 Declarative base: ~/.config/noctalia/config.toml"
      $DRY_RUN_CMD echo "✏️  GUI overrides:    ~/.local/state/noctalia/settings.toml"
      $DRY_RUN_CMD echo "📚 Docs: https://docs.noctalia.dev/noctalia/"
      $DRY_RUN_CMD echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
      $DRY_RUN_CMD echo ""
    '';
  };
}
