#!/bin/bash

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

/usr/bin/python3 disruptions.py check
status=$?

if [ "$status" -eq 2 ]; then
    # A new disruption was inserted, or an existing one changed status.
    # Add notification code here, for example:
    #
    # curl ...
    #

    exit 0
fi

exit "$status"
