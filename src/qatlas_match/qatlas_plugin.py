"""qatlas client CLI plugin: mounts ``qatlas match``.

Registered via the ``qatlas.plugins`` entry-point group (see
pyproject.toml). The qatlas package is imported lazily inside
:func:`plugin` so that importing this module never requires the qatlas
client to be installed — the entry point is only ever loaded by the
qatlas CLI itself.

Protocol v2: the handler receives ``(ctx, argv)`` where ``ctx`` is a
``qatlas.client.plugins.base.CliContext`` carrying the resolved server
URL / token, so server-mode requests reuse the shared config + auth
resolution instead of re-implementing it.
"""

from __future__ import annotations


def plugin():
    """Entry-point factory: return the plugin instance the qatlas CLI mounts."""
    from qatlas.client.plugins.base import CommandSpec, QatlasPlugin

    from qatlas_match import cli

    class MatchPlugin(QatlasPlugin):
        name = "match"

        def available(self) -> bool:
            return True

        def top_level_commands(self) -> dict[str, CommandSpec]:
            return {
                "match": CommandSpec(
                    handler=lambda ctx, argv: cli.main(argv, ctx=ctx),
                    summary="Paper identity matching against the qatlas registry (qatlas-match plugin)",
                    usage="match INPUT... [--doi D | --arxiv A | --openalex O | --qatlas-id Q | --url U | --title T]",
                )
            }

    return MatchPlugin()
