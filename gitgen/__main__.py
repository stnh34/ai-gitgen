"""`python -m gitgen commit` 으로도 실행할 수 있게 한다."""

import sys

from .cli import main

sys.exit(main())
