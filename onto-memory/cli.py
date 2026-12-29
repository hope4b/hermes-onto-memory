"""Discovered by Hermes only for the selected memory provider."""


def register_cli(parser):
    actions = parser.add_subparsers(required=True)
    setup = actions.add_parser("attention", help="Зона внимания Онто")
    setup.add_argument("operation", nargs="?", default="show", help="show, select, add, remove, clear")
    setup.add_argument("spaces", nargs="*", help="Название или UUID, несколько через запятую")
    setup.set_defaults(func=_settings)

    from .personal import settings
    memory = actions.add_parser("personal", help="Отдельное пространство личной памяти")
    memory.set_defaults(func=settings)
    commands = memory.add_subparsers(dest="action", required=True)
    for name in ("show", "clear", "resolve"):
        commands.add_parser(name)


def _settings(args):
    from .attention import automated, execute

    if automated():
        raise SystemExit("Изменяйте настройки Онто в личном терминале.")
    result, status = execute(" ".join([args.operation, *args.spaces]))
    print(result)
    if status:
        raise SystemExit(status)
