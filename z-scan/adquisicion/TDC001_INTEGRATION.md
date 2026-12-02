# TDC001 / APT integration context — 2026-10-06

## Implementation and hardware validation — 2026-10-06

Implemented in **0.3.1**, selecting **TDC001 / APT**, USB serial **83820076**.
The APT hardware-information packet identifies model TDC001 and reports ID
`0x83000001`; the distinct USB serial selects the physical FTDI device. The
adapter accepts the legacy reply endpoint used by this controller and decodes
status with TDC001-specific flags.

On real hardware the adapter read the stationary status, homed the stage, moved
from 0 to 1 mm, returned to 0 mm and closed the handles. The final state was
stationary and homed. The unreferenced encoder first traveled about 38 mm in its
negative coordinate direction while seeking the hardware reference switch; that
coordinate was not yet an absolute position. The separate 1 mm move was then
confirmed in both directions.

The production Tk GUI also connected the saved camera and controller, displayed
a real 1440×1080 preview and then disconnected both handles cleanly at 0 mm.

The CS165CU produced three raw 1440×1080 uint16 frames at 1000 ms / 0 dB. Their
maximum values were 71–76 of 1023, with no visible beam. These are transfer and
hardware checks, not a dark background, illuminated reference or completed scan.
Saved arrays/previews are in `measurements/hardware_check_20261006_163047_TDC001_83820076`.
No external APT Python package was installed; manufacturer protocol packets are
implemented directly.

## Pre-implementation review — 2026-10-05

The operator reports that the experiment moves successfully with a TDC001 using
APT after the KDC101 blockage. Z-scan 0.2.3 still selects KDC101 through XA; this
documentation review does not implement or verify TDC001 control. No device was
opened and no motor command was sent for this review.

Keep the selected runtime: `"C:\Python 3.10\python.exe" -E -s`, 32-bit.
The camera and its SDK lifetime remain independent of the motor backend.

## Verified documentation

- [Thorlabs APT Communications Protocol, issue 15](https://www.thorlabs.com/software/apt/APT_Communications_Protocol_Rev_15.pdf):
  documents TDC001 DC-servo communication and the MTS50-Z8 unit conversion.
  Search returned the manufacturer's indexed protocol text; opening this URL
  currently returned an empty website page, so a local PDF copy has not been
  acquired or checked in. Do not confuse this with a downloaded manual.
- [Thorlabs Motion Controllers protocol, issue 44.1](https://www.thorlabs.com/Software/Motion%20Control/APT_Communications_Protocol.pdf):
  current status-bit applicability identifies the TDC001 error bit and marks
  other controllers' position-error flag inapplicable to TDC001. This corrected
  the earlier generic fault decoding.
- [TDC001 implementation and documentation](https://thorlabs-apt-device.readthedocs.io/en/latest/_modules/thorlabs_apt_device/devices/tdc001.html):
  documents a single-channel controller and device-specific DC status messages.
  Its constructor defaults to `home=True`; an integration using that library
  must explicitly select `home=False`. Its direction/limit-switch interpretation
  also differs by device. This is a library reference, not a new dependency.
- [pylablib motor adapter source](https://pylablib.readthedocs.io/en/stable/_modules/pylablib/devices/Thorlabs/kinesis.html):
  describes FTDI access and stage-specific scaling. Existing older Igor scripts
  use `Thorlabs.KinesisMotor`, but that usage alone does not verify TDC001 behavior
  or package compatibility with the root 32-bit environment.

The standalone TDC001 APT user-manual URL located in older references could not
be retrieved during this review. The protocol and maintained library source are
enough to design the adapter; the operator's actual controller/stage configuration
is still required for hardware validation.

## Adapter scope

Implement an APT motor adapter with the existing `open`, `status`, `home`,
`move_to`, `stop` and `close` contract. Add a controller/backend selector and
remember both its type and serial; replace fixed KDC101 labels where appropriate.
Retain single-instance ownership, serialized requests, cancellation, command logs,
error cleanup and the existing camera/background/reference workflow.

Use a tested TDC001-capable transport, chosen after checking the installed driver
and the software configuration that now works. Native APT DLL calls, FTDI packets
and virtual-COM libraries are different integration routes. Do not assume a DLL
is installed, a COM port is enabled or an old package installs on 32-bit Python.

For an actual **MTS50-Z8**, the manufacturer's documented position scale is
**34304 encoder counts per millimetre**. Confirm that the attached stage is still
this model before using this scale or the 0–50 mm travel policy. Do not use the
controller model alone to infer stage units. Review TDC001-specific status packets,
limit meanings and motion direction instead of reusing XA universal bits blindly.

The existing `tools/diagnose_stage_apt.py` is a KDC101 read-only probe with only
information/position/status requests. It is useful transport context but is not
already a TDC001 motor adapter; its status message must be reviewed for TDC001.

Connect must not home or move automatically, rewrite tuning parameters, or persist
configuration. Validate identity and position first. Validate Home, short moves,
Stop and failure cleanup on the actual mounted stage as a separate step.

## Pre-implementation questions (historical)

- The user supplied USB serial **83820076**; hardware validation used the existing
  MTS50-Z8 profile from the project and prior Kinesis screen.
- The operator reported that APT worked after changing controllers; the initial
  adapter review still required its own direct hardware test, now recorded above.

The initial review was documentation-only. The adapter uses the existing
MTS50-Z8 project profile and has now been exercised on the connected stage.
