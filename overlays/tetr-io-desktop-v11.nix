final: prev: {
  tetrio-desktop = prev.tetrio-desktop.overrideAttrs (old: rec {
    version = "11";
    # src must be overridden too: upstream computes the URL from its own
    # `version` let-binding, so changing `version` here alone does nothing.
    # fetchzip + dpkg unpacks the .deb, matching upstream.
    src = final.fetchzip {
      url = "https://tetr.io/about/desktop/builds/${version}/TETR.IO%20Setup.deb";
      hash = "sha256-/PYQXtzcIdAdJGycrrRDSsNPmPHehOGdFY2YdVv02Lc=";
      nativeBuildInputs = [ final.dpkg ];
    };
  });
}
