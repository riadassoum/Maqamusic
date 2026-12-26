# -*- coding: UTF-8 -*-
# Build customizations for the Maqamusic NVDA add-on.
#
# This file is the standard metadata file used by the NVDA add-on template
# (https://github.com/nvdaaddons/AddonTemplate). It is also read by the bundled
# build.py, which stops if it disagrees with manifest.ini. Editing the values here (name,
# version, author, URL, tested NVDA versions) updates the built add-on.

# Add-on information variables
addon_info = {
    # add-on Name/identifier, internal for NVDA
    "addon_name": "maqamKeyboard",
    # Add-on summary, usually the user visible name of the add-on.
    "addon_summary": "Maqamusic",
    # Add-on description
    "addon_description": (
        "Turn your keyboard into an Arabic maqam instrument — the modal, "
        "quarter-tone system of Middle Eastern (oriental) music — played and "
        "spoken through NVDA, for blind musicians. Press NVDA+shift+p to start, "
        "F1 for commands. Western players new to maqam: see the readme's guide "
        "to Arabic music."
    ),
    # version
    "addon_version": "4.0",
    # Author(s)
    "addon_author": "Riad Assoum",
    # URL for the add-on documentation support
    "addon_url": "https://github.com/riadassoum/maqamusic",
    # URL for the add-on repository where the source code can be found
    "addon_sourceURL": "https://github.com/riadassoum/maqamusic",
    # Documentation file name
    "addon_docFileName": "readme.html",
    # Minimum NVDA version supported (e.g. "2023.1")
    "addon_minimumNVDAVersion": "2026.1",
    # Last NVDA version supported/tested (e.g. "2026.1")
    "addon_lastTestedNVDAVersion": "2026.1",
    # Add-on update channel (default is None, denoting stable releases,
    # and for development releases, use "dev".)
    "addon_updateChannel": None,
    # Add-on license such as GPL 2
    "addon_license": "Free for non-commercial use, see LICENSE",
    # URL for the license document the add-on is licensed under
    "addon_licenseURL": "https://github.com/riadassoum/maqamusic/blob/main/LICENSE",
}

# Define the python files that are the sources of your add-on.
# You can use glob expressions here, they will be expanded.
pythonSources = [
    "globalPlugins/maqamKeyboard/*.py",
    "globalPlugins/maqamKeyboard/soundsets/*.py",
    "globalPlugins/maqamKeyboard/studio/*.py",
]

# Files that contain strings for translation. Usually your python sources.
i18nSources = pythonSources + ["buildVars.py"]

# Files that will be ignored when building the nvda-addon file.
# Paths are relative to the addon directory, not to the root directory of your
# add-on sources.
excludedFiles = []

# Base language for the NVDA add-on.
baseLanguage = "en"

# Markdown extensions for add-on documentation.
markdownExtensions = []

# Custom braille tables to install.
brailleTables = {}

# Custom speech symbols dictionaries to install.
symbolDictionaries = {}
