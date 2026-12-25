# Credits & Upstream Attribution

This application builds on open-source community reverse-engineering work for the GTA VI `ASAV` / `JSAV` save format:

- **[NotHGM/save-garage](https://github.com/NotHGM/save-garage)** (GNU GPL v3)  
  Engine modules `engine/xboxsave.py`, `engine/money.py`, `engine/levels.py`, `engine/featurelib.py`, `engine/growth.py`, and the stats-editing subset in `engine/savedit.py`, as well as documentation of the relationship, criminal profile, and body physique mechanics.
- **[CoreyLyu76 (gta6-save-editor)](https://github.com/NotHGM/save-garage)**  
  Original money-editing research and code incorporated into `engine/money.py`.
- **[Noamb15/gta6-save-to-anything](https://github.com/Noamb15/gta6-save-to-anything)** (MIT License)  
  `ASAV` container format and Xbox 296-byte `Save Game Header` (`file 1`) specification ported into `engine/xboxsave.py`.
- **[alfizari/GTA-6-Save-decrypt](https://github.com/alfizari/GTA-6-Save-decrypt)**  
  Pure-Python `ASAV` / `AES-256-CTR` / `LZ4` pipeline (`engine/gta6_save_tool.py`).
