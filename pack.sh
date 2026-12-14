#!/bin/bash
pyinstaller --onedir --windowed \
            --name legacyiOSProxy \
            --collect-all patchright \
            --add-data "css:css" \
            --add-data "html:html" \
            --add-data "js:js" \
            --add-data "images:images" \
            --add-data "tools:tools" \
            main.py
strip -x dist/legacyiOSProxy.app/Contents/Frameworks/patchright/driver/node
echo "===== pack done! ====="