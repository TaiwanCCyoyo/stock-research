import json
from typing import Any

from wave6_calibrate import HERE
from wave6_input import unpack
from wave6_probe import bench
from wave7b import compute
from wave_reader import Archive

from research_core.live_producer import assert_producer_idle
from research_core.research_measurement_v1 import phase_receipt, resource_sample
from research_core.strength_flags_run_v1 import representative_codes

if __name__ == "__main__":
    assert_producer_idle()
    with Archive(motion=False) as a:
        codes = sorted(representative_codes(a.codes))
        t = resource_sample()
        jobs = [unpack(a, c) for c in codes]
        read = phase_receipt("read", t, resource_sample())
        result: dict[str, Any] = bench(jobs, compute)
        print(read["wall_seconds"], [(n, v["elapsed"]["wall_seconds"], v["startup"], v["peak"]) for n, v in result["workers"].items()])
        (HERE / "wave7b_probe.json").write_text(json.dumps(dict(sample=codes, read=read, measure=result), indent=1))
