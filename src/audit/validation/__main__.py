"""Allow ``python -m src.audit.validation.run_suite`` invocation."""
from .run_suite import main
import sys
sys.exit(main())
