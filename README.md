# Skyss Line 490 Disruption Monitor

This program checks Entur for disruptions affecting Skyss boat line 490, stores disruption history in `situations.sqlite`, and records a new row only when a disruption appears or changes status. `python3 disruptions.py check` performs a check, while `python3 disruptions.py log` prints the stored history. The included cron setup runs the checker every 10 minutes and persists across reboots.

Setup:

```bash
git clone <repository-url>
cd <repository-directory>
./install.sh
```
