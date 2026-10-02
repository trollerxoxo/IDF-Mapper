# EnergyPlus IDD (vendored)

- **File:** `V25-1-0-Energy+.idd`
- **Version:** EnergyPlus 25.1.0 (`IDD_BUILD 68a4a7c774`)
- **Why:** Fixtures (`ev3.idf`, `6A.idf`) and mapped outputs target EP 25.1. eppy needs a matching IDD to load/edit IDF objects.
- **Source:** Provided EnergyPlus 25.1 IDD (same content as the EP 25.1 release `Energy+.idd`).

`idf_mod.idf_parse.ensure_idd()` points eppy at this file. Tests and CLI run without a system EnergyPlus install.
