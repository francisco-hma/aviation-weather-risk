"""Physical formulas for the upper-air hazards (phases 4-6).

Pure numpy functions, no I/O.  Every formula names its source in the docstring; constants that are
design choices of this project (not taken from a source) are marked as such.

* :mod:`awr.physics.thermo`      saturation vapour pressure (Murphy and Koop 2005), humidity conversions,
  potential temperature, ICAO standard atmosphere, interpolation in ln p.
* :mod:`awr.physics.kinematics`  horizontal derivatives on the sphere, velocity-gradient tensor,
  divergence, vorticity, deformation.
* :mod:`awr.physics.cat`         clear-air-turbulence indices: vertical wind shear, N^2, Richardson number,
  Ellrod TI1 / TI2.
* :mod:`awr.physics.icing`       temperature / relative-humidity icing algorithms.
* :mod:`awr.physics.contrails`   Schmidt-Appleman criterion (Schumann 1996), ice supersaturation.
"""
