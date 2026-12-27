"""Console twin of the app: the guardian, or --restore from the Start menu."""
import sys

import launcher

if sys.argv[1:] == ["--restore"]:
    code = launcher.run_helper("sensrand.restore").main()
    input("Press Enter to close.")
    sys.exit(code)
launcher.run_helper("sensrand.guardian").main()
