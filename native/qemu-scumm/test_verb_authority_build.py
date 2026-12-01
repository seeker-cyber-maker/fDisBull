from pathlib import Path
import subprocess
import tempfile
from verb_composition import U16, U8, vbt_bytes

def test_verb_authority():
    here = Path(__file__).resolve().parent
    src = here / "overlay/target/scumm"
    with tempfile.TemporaryDirectory(prefix="verb-authority-") as tmp:
        binary = Path(tmp) / "test"
        subprocess.run(["cc", "-std=c11", "-pedantic", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", "-I", str(src), str(here / "test_verb_authority.c"), str(src / "verb_authority.c"), str(src / "source_view.c"), str(src / "text_logic.c"), "-o", str(binary)], check=True)
        result = subprocess.check_output([str(binary), "snapshot"], text=True).strip()
        rows = [{"slot": i, **{k: 0 for k in U16 + U8}, "name_pc": 0, "name_size": 0, "source": None} for i in range(100)]
        rows[1].update(id=7, mode=1, name_size=1, source={"view_id": 2, "slot_generation": 3, "code_sha256": "b" * 64})
        assert result == vbt_bytes(rows, 2, 1, 0, "c" * 64, 9, 4).hex()
