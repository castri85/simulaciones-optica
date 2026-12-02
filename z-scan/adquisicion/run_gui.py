"""Launch the Z-scan interface without installing the package."""

if __name__ == "__main__":
    # Keep version queries independent of Tk and the hardware SDK.
    import argparse
    from zscan.version import APP_VERSION

    parser = argparse.ArgumentParser(description="Igor Z-scan · CS165CU / MTS50-Z8")
    parser.add_argument("--version", action="version", version=f"Igor Z-scan v{APP_VERSION}")
    parser.parse_args()
    # Fail before importing the GUI if the wrong interpreter was selected.
    from zscan.runtime import validate_runtime
    validate_runtime()
    from zscan.gui import main

    main()
