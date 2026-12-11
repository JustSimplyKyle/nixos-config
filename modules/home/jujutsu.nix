# Jujutsu (jj) version control.
# Identity ([user] name/email) is intentionally NOT set here: put it in
# ~/.config/jj/conf.d/user.toml (unmanaged) so it stays out of the repo.
{ ... }:
{
  programs.jujutsu = {
    enable = true;
    settings = {
      ui = {
        default-command = "log";
        # Page through delta (Colemak keys, see lazygit.nix); delta needs git-style diffs
        pager = "delta";
        diff-formatter = ":git";
      };

      aliases = {
        # Only bookmarked tips and the working copy
        tips = [
          "log"
          "-r"
          "bookmarks() | @"
        ];
      };

      templates.log = "my_log";

      # change-id[bookmarks]  time  user  [flags]
      # description on the second line
      template-aliases.my_log = ''
        separate(" ",
          format_short_change_id(change_id) ++ if(bookmarks, "[" ++ bookmarks ++ "]"),
          format_timestamp(committer.timestamp()),
          author.name(),
          if(conflict, label("conflict", "(conflict)")),
          if(empty, label("empty", "(empty)")),
        ) ++ "\n" ++
        if(description, description.first_line(), label("description placeholder", "(no description set)")) ++ "\n"
      '';

      colors.bookmarks = {
        fg = "blue";
        bold = true;
      };
    };
  };
}
