# Security

ColorGD runs inside Blender with the user's permissions. It reads media,
LUT, preset and project files and starts FFmpeg / FFprobe as separate
processes with argument lists (never through a shell).

If you find a way for a crafted file (project, preset, LUT, CDL or media
file) to run code, write outside the chosen export location or crash Blender,
please **do not open a public issue**. Report it privately through GitHub's
*Security → Report a vulnerability* on this repository. You will get an
answer within a week.
