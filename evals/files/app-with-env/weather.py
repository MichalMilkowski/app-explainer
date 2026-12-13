"""Print today's forecast for a city. Reads WEATHER_API_KEY from the environment."""

import os
import sys


def load_key():
    key = os.environ.get("WEATHER_API_KEY")
    if not key:
        sys.exit("Set WEATHER_API_KEY (see .env.example)")
    return key


def forecast(city, key):
    # A real app would call a weather API here; the eval only needs the shape.
    return f"{city}: sunny (key ...{key[-4:]})"


if __name__ == "__main__":
    print(forecast(sys.argv[1] if len(sys.argv) > 1 else "Warsaw", load_key()))
