// Streaming adapter. Compile separately against each upstream header.
#include <control_toolbox/rate_limiter.hpp>
#include <cmath>
#include <iostream>
#include <limits>

using Limiter = control_toolbox::RateLimiter<double>;
const double off = std::numeric_limits<double>::quiet_NaN();

int main() {
  int a, b, c, d;
  while (std::cin >> a >> b >> c >> d) {
#ifdef AXIS
    int e, f;
    if (!(std::cin >> e >> f)) return 2;
    double value = b, control = b;
    const double minimum = e ? -e : off;
    Limiter experiment(off, off, -c, d, minimum, f ? f : off);
    Limiter reference(off, off, -c, d, minimum, f ? f : (e ? e : c));
    experiment.limit_first_derivative(value, a, 0.25);
    reference.limit_first_derivative(control, a, 0.25);
#else
    double value = c, control = c;
    Limiter experiment(off, off, off, off, off, off, -d, d);
    experiment.limit_second_derivative(value, b, a, 0.25);
    experiment.limit_second_derivative(control, b, b, 0.25);
#endif
    if (!std::isfinite(value) || !std::isfinite(control)) return 3;
    std::cout << value << ' ' << control << '\n';
  }
  return 0;
}
