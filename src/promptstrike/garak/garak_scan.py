"""Operator-only evidence runner; configure through a JSON file, without flags."""
import json
import os
from pathlib import Path

from .garak_service import AuthorizedTarget, GarakError, GarakService, ScanRequest


def main():
    path = Path(os.environ.get('PROMPTSTRIKE_SCAN_CONFIG', 'garak-scan.json'))
    try:
        config = json.loads(path.read_text())
        if config.get('authorized_local_test') is not True:
            raise ValueError('Confirm authorized_local_test in the operator configuration.')
        request = ScanRequest(**config['request'])
        # This entry point is for a trusted operator, not an HTTP request handler.
        target = AuthorizedTarget(**config['authorized_target'])
        result = GarakService.from_environment(Path(config.get('output_dir', 'garak-results'))).execute(request, target)
        print(json.dumps(result.to_dict(), indent=2))
        return 0 if result.status == 'finished' else 1
    except (OSError, ValueError, TypeError, KeyError, GarakError) as error:
        print(json.dumps({'status': 'error', 'error': {'code': getattr(error, 'code', 'invalid_config'), 'message': str(error)}}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
