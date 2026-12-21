"""docsbrain: build an Obsidian vault (a 'brain') from a docs source repository.

The core (``docsbrain.core``) fetches, links, organises, indexes and opens the
brain. Each docs source has an adapter (``docsbrain.adapters``) that finds the
latest version, converts pages to Markdown and reads the navigation.
"""

__version__ = "0.4.0"
