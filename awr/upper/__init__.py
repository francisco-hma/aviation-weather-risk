"""Shared upper-air extraction layer for phases 4-6 (``phase4-plan.md`` section 16).

* :mod:`awr.upper.schema`   frozen stored schema (``docs/upper_air_schema.md``)
* :mod:`awr.upper.gefs`     GEFS v12 on AWS: ``.idx``, merged byte ranges, GRIB2 decode
* :mod:`awr.upper.ifs`      optional IFS ENS virtual archive reader (complement, not the base)
* :mod:`awr.upper.points`   fixed points, Iberian box, dynamic (PIREP) points -> grid cells
* :mod:`awr.upper.derive`   grids of one member-lead -> stored primitives
* :mod:`awr.upper.extract`  streaming, resumable, disk-guarded runner
* ``python -m awr.upper``   CLI: ``schema``, ``pilot``, ``extract``, ``status``
"""
