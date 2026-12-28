"""Read C code from Wine patches for the portable tests."""


def marked(name, patch):
    """Return the C code between the markers as it appears after the patch."""
    lines, inside = [], False
    for line in patch.read_text().splitlines():
        if not inside:
            inside = line.startswith('+') and f'{name}: begin' in line
        elif line.startswith('+') and f'{name}: end' in line:
            return '\n'.join(lines)
        elif line.startswith((' ', '+')):
            lines.append(line[1:])
        elif not line.startswith('-'):
            raise AssertionError(f'Keep both "{name}" markers in the same hunk of {patch.name}.')
    raise AssertionError(f'{patch.name} does not contain a complete pair of "{name}" markers.')
