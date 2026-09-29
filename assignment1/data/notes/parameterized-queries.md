# Parameterized database queries

Original educational note for this assignment; not an official course handout.

Database parameters represent values, not SQL syntax. Pass search strings and resource identifiers separately from a fixed statement through SQLite placeholders. Do not create SQL by inserting user text into a statement. Table names and selected columns should remain application-owned constants.

A search interface can still impose a small result limit and restrict the searchable columns. For literal substring search, instr can avoid giving percent and underscore characters special wildcard meaning. Testing a quote-containing query should demonstrate that it is treated as ordinary data and cannot alter the database.

Reference: [Parameterized database queries](https://docs.python.org/3.13/library/sqlite3.html).
