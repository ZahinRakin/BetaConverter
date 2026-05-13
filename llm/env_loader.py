#!/usr/bin/env python3
"""
Environment loader for .env file support.
Import this module at the beginning of your scripts to load .env variables.

Usage:
    from converter.llm.env_loader import load_env
    load_env()  # loads variables from .env file in project root
"""

import os
from pathlib import Path


def load_env() -> None:
    """Load environment variables from .env file in project root."""
    # Find project root (parent of converter directory)
    current_dir = Path(__file__).parent.parent.parent
    env_file = current_dir / ".env"
    
    if not env_file.exists():
        print(f"Warning: .env file not found at {env_file}")
        return
    
    try:
        with open(env_file, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                # Skip comments and empty lines
                if not line or line.startswith('#'):
                    continue
                # Parse KEY=VALUE
                if '=' in line:
                    key, value = line.split('=', 1)
                    key = key.strip()
                    value = value.strip()
                    # Remove surrounding quotes if present
                    if (value.startswith('"') and value.endswith('"')) or \
                       (value.startswith("'") and value.endswith("'")):
                        value = value[1:-1]
                    # Only set if not already set
                    if key and not os.getenv(key):
                        os.environ[key] = value
    except Exception as e:
        print(f"Warning: Failed to load .env file: {e}")
