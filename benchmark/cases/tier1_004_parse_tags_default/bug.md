Tag parsing leaks state between calls: parsing an empty string right after parsing 'x' returns ['x'] instead of an empty list.
