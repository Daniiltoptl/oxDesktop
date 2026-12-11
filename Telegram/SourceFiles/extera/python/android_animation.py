"""android.animation, android.view.animation and Telegram interpolators.

The desktop UI bridge animates views itself (ViewPropertyAnimator becomes an
"animate" op). Plugin-side animators therefore do not tick frame by frame:
they report start, one update at the start value, one at the end value
after the duration, then end. Listener callbacks arrive in the same order as
on Android, which is what plugins rely on.
"""

import math
import threading


def _call(listener, method, *args):
    if listener is None:
        return None
    fn = getattr(listener, method, None)
    if fn is None and callable(listener) and method in ("run", "onAnimationUpdate", "onAnimationEnd"):
        fn = listener
    if not callable(fn):
        return None
    try:
        return fn(*args)
    except Exception as error:
        try:
            import extera_host
            extera_host.log("animation listener %s failed: %s: %s" % (method, type(error).__name__, error))
        except Exception:
            pass
        return None


def _later(fn, delay_ms):
    delay_ms = max(0, int(delay_ms or 0))
    try:
        from android_utils import run_on_ui_thread
        run_on_ui_thread(fn, delay_ms)
    except Exception:
        if delay_ms:
            timer = threading.Timer(delay_ms / 1000.0, fn)
            timer.daemon = True
            timer.start()
        else:
            fn()


def _interface(name, methods):
    attrs = {"_java_name": name, "java_name": name, "__javainterfaces__": (name,)}
    for method, default in methods.items():
        attrs[method] = (lambda value: lambda self, *a, **k: value)(default)
    return type(name.rsplit("$", 1)[-1].rsplit(".", 1)[-1], (), attrs)


# Interpolators

class TimeInterpolator:
    _java_name = "android.animation.TimeInterpolator"

    def getInterpolation(self, t):
        return float(t)


class Interpolator(TimeInterpolator):
    _java_name = "android.view.animation.Interpolator"


class BaseInterpolator(Interpolator):
    _java_name = "android.view.animation.BaseInterpolator"


class LinearInterpolator(BaseInterpolator):
    _java_name = "android.view.animation.LinearInterpolator"

    def __init__(self, *args):
        pass


class AccelerateInterpolator(BaseInterpolator):
    _java_name = "android.view.animation.AccelerateInterpolator"

    def __init__(self, factor=1.0, *args):
        self._factor = float(factor) if isinstance(factor, (int, float)) else 1.0

    def getInterpolation(self, t):
        t = float(t)
        return t * t if self._factor == 1.0 else math.pow(t, 2 * self._factor)


class DecelerateInterpolator(BaseInterpolator):
    _java_name = "android.view.animation.DecelerateInterpolator"

    def __init__(self, factor=1.0, *args):
        self._factor = float(factor) if isinstance(factor, (int, float)) else 1.0

    def getInterpolation(self, t):
        t = float(t)
        if self._factor == 1.0:
            return 1.0 - (1.0 - t) * (1.0 - t)
        return 1.0 - math.pow(1.0 - t, 2 * self._factor)


class AccelerateDecelerateInterpolator(BaseInterpolator):
    _java_name = "android.view.animation.AccelerateDecelerateInterpolator"

    def __init__(self, *args):
        pass

    def getInterpolation(self, t):
        return math.cos((float(t) + 1) * math.pi) / 2.0 + 0.5


class OvershootInterpolator(BaseInterpolator):
    _java_name = "android.view.animation.OvershootInterpolator"

    def __init__(self, tension=2.0, *args):
        self._tension = float(tension) if isinstance(tension, (int, float)) else 2.0

    def getInterpolation(self, t):
        t = float(t) - 1.0
        return t * t * ((self._tension + 1) * t + self._tension) + 1.0


class AnticipateInterpolator(BaseInterpolator):
    _java_name = "android.view.animation.AnticipateInterpolator"

    def __init__(self, tension=2.0, *args):
        self._tension = float(tension) if isinstance(tension, (int, float)) else 2.0

    def getInterpolation(self, t):
        t = float(t)
        return t * t * ((self._tension + 1) * t - self._tension)


class AnticipateOvershootInterpolator(BaseInterpolator):
    _java_name = "android.view.animation.AnticipateOvershootInterpolator"

    def __init__(self, tension=2.0, extra=1.5, *args):
        tension = float(tension) if isinstance(tension, (int, float)) else 2.0
        self._tension = tension * (float(extra) if isinstance(extra, (int, float)) else 1.5)

    def getInterpolation(self, t):
        t = float(t)
        s = self._tension

        def a(x):
            return x * x * ((s + 1) * x - s)

        def o(x):
            return x * x * ((s + 1) * x + s)
        if t < 0.5:
            return 0.5 * a(t * 2.0)
        return 0.5 * (o(t * 2.0 - 2.0) + 2.0)


class BounceInterpolator(BaseInterpolator):
    _java_name = "android.view.animation.BounceInterpolator"

    def __init__(self, *args):
        pass

    def getInterpolation(self, t):
        t = float(t) * 1.1226

        def bounce(x):
            return x * x * 8.0
        if t < 0.3535:
            return bounce(t)
        if t < 0.7408:
            return bounce(t - 0.54719) + 0.7
        if t < 0.9644:
            return bounce(t - 0.8526) + 0.9
        return bounce(t - 1.0435) + 0.95


class CycleInterpolator(BaseInterpolator):
    _java_name = "android.view.animation.CycleInterpolator"

    def __init__(self, cycles=1.0, *args):
        self._cycles = float(cycles) if isinstance(cycles, (int, float)) else 1.0

    def getInterpolation(self, t):
        return math.sin(2 * self._cycles * math.pi * float(t))


class _Bezier(BaseInterpolator):
    """Cubic bezier from (0,0) to (1,1); same solver as Telegram."""

    def __init__(self, *args):
        if len(args) == 2:
            args = (_coord(args[0], "x"), _coord(args[0], "y"), _coord(args[1], "x"), _coord(args[1], "y"))
        values = [float(v) for v in (list(args) + [0, 0, 1, 1])[:4]]
        self._x1, self._y1, self._x2, self._y2 = values
        self._cx = 3.0 * self._x1
        self._bx = 3.0 * (self._x2 - self._x1) - self._cx
        self._ax = 1.0 - self._cx - self._bx
        self._cy = 3.0 * self._y1
        self._by = 3.0 * (self._y2 - self._y1) - self._cy
        self._ay = 1.0 - self._cy - self._by

    def _x(self, t):
        return t * (self._cx + t * (self._bx + t * self._ax))

    def _y(self, t):
        return t * (self._cy + t * (self._by + t * self._ay))

    def _dx(self, t):
        return self._cx + t * (2 * self._bx + 3 * self._ax * t)

    def getXForTime(self, time):
        x = float(time)
        for _ in range(14):
            z = self._x(x) - float(time)
            if abs(z) < 1e-3:
                break
            derivative = self._dx(x)
            if abs(derivative) < 1e-6:
                break
            x -= z / derivative
        return x

    def getBezierCoordinateX(self, time):
        return self._x(float(time))

    def getBezierCoordinateY(self, time):
        return self._y(float(time))

    def getXDerivate(self, t):
        return self._dx(float(t))

    def getInterpolation(self, time):
        time = float(time)
        if time <= 0.0:
            return 0.0
        if time >= 1.0:
            return 1.0
        return self._y(self.getXForTime(time))


def _coord(point, axis):
    value = getattr(point, axis, None)
    if value is None and isinstance(point, (list, tuple)):
        value = point[0 if axis == "x" else 1]
    return float(value or 0)


class PathInterpolator(_Bezier):
    _java_name = "android.view.animation.PathInterpolator"


class _StaticFromSources(type):
    """Static constants (EASE_OUT, ...) as declared in Telegram's sources."""

    def __getattr__(cls, item):
        if item.startswith("_"):
            raise AttributeError(item)
        import android_api
        value = android_api.static_field(cls._java_name, item, android_api._SENTINEL)
        if value is android_api._SENTINEL:
            raise AttributeError(item)
        setattr(cls, item, value)
        return value


class CubicBezierInterpolator(_Bezier, metaclass=_StaticFromSources):
    _java_name = "org.telegram.ui.Components.CubicBezierInterpolator"


class FastOutSlowInInterpolator(_Bezier):
    _java_name = "androidx.interpolator.view.animation.FastOutSlowInInterpolator"

    def __init__(self, *args):
        super().__init__(0.4, 0.0, 0.2, 1.0)


class FastOutLinearInInterpolator(_Bezier):
    _java_name = "androidx.interpolator.view.animation.FastOutLinearInInterpolator"

    def __init__(self, *args):
        super().__init__(0.4, 0.0, 1.0, 1.0)


class LinearOutSlowInInterpolator(_Bezier):
    _java_name = "androidx.interpolator.view.animation.LinearOutSlowInInterpolator"

    def __init__(self, *args):
        super().__init__(0.0, 0.0, 0.2, 1.0)


def interpolate(interpolator, fraction):
    fn = getattr(interpolator, "getInterpolation", None)
    if callable(fn):
        try:
            return float(fn(float(fraction)))
        except Exception:
            pass
    return float(fraction)


# Animators

class Animator:
    _java_name = "android.animation.Animator"
    DURATION_INFINITE = -1

    AnimatorListener = _interface("android.animation.Animator$AnimatorListener", {
        "onAnimationStart": None, "onAnimationEnd": None,
        "onAnimationCancel": None, "onAnimationRepeat": None})
    AnimatorPauseListener = _interface("android.animation.Animator$AnimatorPauseListener", {
        "onAnimationPause": None, "onAnimationResume": None})

    def __init__(self, *args):
        self._listeners = []
        self._pause_listeners = []
        self._duration = 300
        self._delay = 0
        self._interpolator = None
        self._running = False
        self._started = False
        self._paused = False
        self._generation = 0
        self._target = None

    def addListener(self, listener):
        if listener is not None and listener not in self._listeners:
            self._listeners.append(listener)

    def removeListener(self, listener):
        if listener in self._listeners:
            self._listeners.remove(listener)

    def removeAllListeners(self):
        self._listeners = []
        self._pause_listeners = []

    def getListeners(self):
        return list(self._listeners)

    def addPauseListener(self, listener):
        self._pause_listeners.append(listener)

    def removePauseListener(self, listener):
        if listener in self._pause_listeners:
            self._pause_listeners.remove(listener)

    def setDuration(self, duration):
        self._duration = max(0, int(duration))
        return self

    def getDuration(self):
        return self._duration

    def getTotalDuration(self):
        return self._delay + self._duration

    def setStartDelay(self, delay):
        self._delay = max(0, int(delay))

    def getStartDelay(self):
        return self._delay

    def setInterpolator(self, interpolator):
        self._interpolator = interpolator

    def getInterpolator(self):
        return self._interpolator

    def setTarget(self, target):
        self._target = target

    def isRunning(self):
        return self._running

    def isStarted(self):
        return self._started

    def isPaused(self):
        return self._paused

    def start(self):
        if self._started:
            self.cancel()
        self._generation += 1
        generation = self._generation
        self._started = True
        self._running = self._delay == 0
        for listener in list(self._listeners):
            _call(listener, "onAnimationStart", self)
        self._on_start()

        def finish():
            if self._generation == generation and self._started:
                self._finish(cancelled=False)
        _later(finish, self.getTotalDuration())

    def _on_start(self):
        pass

    def _on_end(self):
        pass

    def _finish(self, cancelled):
        self._generation += 1
        self._started = False
        self._running = False
        if not cancelled:
            self._on_end()
        for listener in list(self._listeners):
            if cancelled:
                _call(listener, "onAnimationCancel", self)
            _call(listener, "onAnimationEnd", self)

    def cancel(self):
        if self._started:
            self._finish(cancelled=True)

    def end(self):
        if not self._started:
            for listener in list(self._listeners):
                _call(listener, "onAnimationStart", self)
            self._started = True
        self._finish(cancelled=False)

    def pause(self):
        if self._started and not self._paused:
            self._paused = True
            for listener in list(self._pause_listeners):
                _call(listener, "onAnimationPause", self)

    def resume(self):
        if self._paused:
            self._paused = False
            for listener in list(self._pause_listeners):
                _call(listener, "onAnimationResume", self)

    def clone(self):
        import copy
        return copy.copy(self)

    def setupStartValues(self):
        pass

    def setupEndValues(self):
        pass


class AnimatorListenerAdapter(Animator.AnimatorListener, Animator.AnimatorPauseListener):
    _java_name = "android.animation.AnimatorListenerAdapter"

    def __init__(self, *args):
        pass


class ValueAnimator(Animator):
    _java_name = "android.animation.ValueAnimator"
    RESTART = 1
    REVERSE = 2
    INFINITE = -1

    AnimatorUpdateListener = _interface("android.animation.ValueAnimator$AnimatorUpdateListener", {
        "onAnimationUpdate": None})

    def __init__(self, *args):
        super().__init__()
        self._values = [0.0, 1.0]
        self._kind = "float"
        self._evaluator = None
        self._update_listeners = []
        self._value = None
        self._fraction = 0.0
        self._repeat = 0
        self._repeat_mode = 1
        self._reversed = False

    @classmethod
    def ofFloat(cls, *values):
        animator = cls()
        animator.setFloatValues(*values)
        return animator

    @classmethod
    def ofInt(cls, *values):
        animator = cls()
        animator.setIntValues(*values)
        return animator

    @classmethod
    def ofArgb(cls, *values):
        animator = cls.ofInt(*values)
        animator._kind = "argb"
        return animator

    @classmethod
    def ofObject(cls, evaluator, *values):
        animator = cls()
        animator._evaluator = evaluator
        animator._kind = "object"
        animator._values = _flatten(values)
        return animator

    def setFloatValues(self, *values):
        self._values = [float(v) for v in _flatten(values)] or [0.0]
        self._kind = "float"

    def setIntValues(self, *values):
        self._values = [int(v) for v in _flatten(values)] or [0]
        self._kind = "int"

    def setObjectValues(self, *values):
        self._values = _flatten(values)
        self._kind = "object"

    def setEvaluator(self, evaluator):
        self._evaluator = evaluator

    def getValues(self):
        return list(self._values)

    def setDuration(self, duration):
        super().setDuration(duration)
        return self

    def addUpdateListener(self, listener):
        if listener is not None:
            self._update_listeners.append(listener)

    def removeUpdateListener(self, listener):
        if listener in self._update_listeners:
            self._update_listeners.remove(listener)

    def removeAllUpdateListeners(self):
        self._update_listeners = []

    def setRepeatCount(self, count):
        self._repeat = int(count)

    def getRepeatCount(self):
        return self._repeat

    def setRepeatMode(self, mode):
        self._repeat_mode = int(mode)

    def getRepeatMode(self):
        return self._repeat_mode

    def getAnimatedValue(self, *args):
        return self._value

    def getAnimatedFraction(self):
        return self._fraction

    def getCurrentPlayTime(self):
        return int(self._fraction * self._duration)

    def setCurrentPlayTime(self, ms):
        if self._duration:
            self.setCurrentFraction(float(ms) / self._duration)

    def setCurrentFraction(self, fraction):
        self._set_fraction(max(0.0, min(1.0, float(fraction))))

    def reverse(self):
        self._reversed = not self._reversed
        self.start()

    def _value_at(self, fraction):
        values = self._values if not self._reversed else list(reversed(self._values))
        if not values:
            return None
        if len(values) == 1:
            return values[0]
        eased = interpolate(self._interpolator, fraction) if self._interpolator is not None else \
            AccelerateDecelerateInterpolator().getInterpolation(fraction)
        segments = len(values) - 1
        position = min(max(eased, 0.0), 1.0) * segments
        index = min(int(position), segments - 1)
        local = position - index
        start, end = values[index], values[index + 1]
        if self._evaluator is not None:
            evaluate = getattr(self._evaluator, "evaluate", None)
            if callable(evaluate):
                return evaluate(local, start, end)
        if self._kind == "argb":
            return _argb(local, int(start), int(end))
        if self._kind == "int":
            return int(round(start + (end - start) * local))
        if self._kind == "float":
            return float(start) + (float(end) - float(start)) * local
        return end if local >= 1.0 else start

    def _set_fraction(self, fraction):
        self._fraction = fraction
        self._value = self._value_at(fraction)
        self._apply_value(self._value)
        for listener in list(self._update_listeners):
            _call(listener, "onAnimationUpdate", self)

    def _apply_value(self, value):
        pass

    def _on_start(self):
        self._set_fraction(0.0)

    def _on_end(self):
        self._set_fraction(1.0)


class ObjectAnimator(ValueAnimator):
    _java_name = "android.animation.ObjectAnimator"

    def __init__(self, *args):
        super().__init__()
        self._property = None

    @classmethod
    def _make(cls, target, prop, kind, values):
        animator = cls()
        animator._target = target
        animator._property = prop
        if kind == "float":
            animator.setFloatValues(*values)
        elif kind == "int":
            animator.setIntValues(*values)
        else:
            animator.setObjectValues(*values)
            animator._kind = kind
        return animator

    @classmethod
    def ofFloat(cls, target=None, prop=None, *values):
        return cls._make(target, prop, "float", values)

    @classmethod
    def ofInt(cls, target=None, prop=None, *values):
        return cls._make(target, prop, "int", values)

    @classmethod
    def ofArgb(cls, target=None, prop=None, *values):
        animator = cls._make(target, prop, "int", values)
        animator._kind = "argb"
        return animator

    @classmethod
    def ofObject(cls, target=None, prop=None, evaluator=None, *values):
        animator = cls._make(target, prop, "object", values)
        animator._evaluator = evaluator
        return animator

    def setPropertyName(self, name):
        self._property = name

    def getPropertyName(self):
        return _property_name(self._property)

    def setDuration(self, duration):
        super().setDuration(duration)
        return self

    def _apply_value(self, value):
        target, prop = self._target, self._property
        if target is None or prop is None or value is None:
            return
        setter = getattr(prop, "set", None)
        if callable(setter) and not isinstance(prop, str):
            try:
                setter(target, value)
                return
            except Exception:
                pass
        name = _property_name(prop)
        if not name:
            return
        method = getattr(target, "set" + name[:1].upper() + name[1:], None)
        if callable(method):
            try:
                method(value)
            except Exception:
                pass


class AnimatorSet(Animator):
    _java_name = "android.animation.AnimatorSet"

    def __init__(self, *args):
        super().__init__()
        self._children = []  # (animator, delay_ms)
        self._duration = -1

    def playTogether(self, *animators):
        for animator in _flatten(animators):
            self._children.append([animator, 0])

    def playSequentially(self, *animators):
        offset = 0
        for animator in _flatten(animators):
            self._children.append([animator, offset])
            offset += _total(animator)

    def play(self, animator):
        self._children.append([animator, 0])
        return _SetBuilder(self, animator)

    def getChildAnimations(self):
        return [child[0] for child in self._children]

    def setDuration(self, duration):
        self._duration = max(0, int(duration))
        for animator, _offset in self._children:
            animator.setDuration(duration)
        return self

    def getDuration(self):
        return self._duration

    def setInterpolator(self, interpolator):
        super().setInterpolator(interpolator)
        for animator, _offset in self._children:
            animator.setInterpolator(interpolator)

    def getTotalDuration(self):
        end = 0
        for animator, offset in self._children:
            end = max(end, offset + _total(animator))
        return self._delay + end

    def _on_start(self):
        for animator, offset in self._children:
            delay = self._delay + offset
            if delay:
                _later((lambda a: lambda: a.start())(animator), delay)
            else:
                animator.start()

    def cancel(self):
        for animator, _offset in self._children:
            animator.cancel()
        super().cancel()

    def end(self):
        for animator, _offset in self._children:
            animator.end()
        super().end()


class _SetBuilder:
    def __init__(self, owner, anchor):
        self._owner = owner
        self._anchor = anchor

    def _entry(self, animator):
        for entry in self._owner._children:
            if entry[0] is animator:
                return entry
        entry = [animator, 0]
        self._owner._children.append(entry)
        return entry

    def with_(self, animator):
        self._entry(animator)[1] = self._entry(self._anchor)[1]
        return self

    def before(self, animator):
        anchor = self._entry(self._anchor)
        self._entry(animator)[1] = anchor[1] + _total(self._anchor)
        return self

    def after(self, value):
        if isinstance(value, (int, float)):
            self._entry(self._anchor)[1] = int(value)
        else:
            other = self._entry(value)
            self._entry(self._anchor)[1] = other[1] + _total(value)
        return self

    def __getattr__(self, item):
        # Chaquopy exposes the Java method "with" as "with_"; accept both.
        if item == "with":
            return self.with_
        raise AttributeError(item)


def _total(animator):
    getter = getattr(animator, "getTotalDuration", None)
    try:
        return max(0, int(getter())) if callable(getter) else 0
    except Exception:
        return 0


def _flatten(values):
    result = []
    for value in values:
        if isinstance(value, (list, tuple)):
            result.extend(value)
        elif hasattr(value, "toArray") and not isinstance(value, (str, bytes)):
            try:
                result.extend(list(value.toArray()))
            except Exception:
                result.append(value)
        else:
            result.append(value)
    return result


def _property_name(prop):
    if prop is None:
        return ""
    if isinstance(prop, str):
        return prop
    for attr in ("getName", "_name", "name"):
        value = getattr(prop, attr, None)
        try:
            value = value() if callable(value) else value
        except Exception:
            value = None
        if isinstance(value, str) and value:
            return value.rsplit(".", 1)[-1]
    return ""


def _argb(fraction, start, end):
    result = 0
    for shift in (24, 16, 8, 0):
        a = (start >> shift) & 0xFF
        b = (end >> shift) & 0xFF
        result |= (int(round(a + (b - a) * fraction)) & 0xFF) << shift
    return result - (1 << 32) if result & 0x80000000 else result


class ArgbEvaluator:
    _java_name = "android.animation.ArgbEvaluator"

    @staticmethod
    def getInstance():
        return ArgbEvaluator()

    def evaluate(self, fraction, start, end):
        return _argb(float(fraction), int(start), int(end))


class FloatEvaluator:
    _java_name = "android.animation.FloatEvaluator"

    def evaluate(self, fraction, start, end):
        return float(start) + (float(end) - float(start)) * float(fraction)


class IntEvaluator:
    _java_name = "android.animation.IntEvaluator"

    def evaluate(self, fraction, start, end):
        return int(int(start) + (int(end) - int(start)) * float(fraction))


class _ViewProperty:
    def __init__(self, name):
        self._name = name

    def getName(self):
        return self._name

    def set(self, view, value):
        method = getattr(view, "set" + self._name[:1].upper() + self._name[1:], None)
        if callable(method):
            method(value)

    def get(self, view):
        method = getattr(view, "get" + self._name[:1].upper() + self._name[1:], None)
        return method() if callable(method) else 0.0


VIEW_PROPERTIES = {
    "ALPHA": _ViewProperty("alpha"),
    "TRANSLATION_X": _ViewProperty("translationX"),
    "TRANSLATION_Y": _ViewProperty("translationY"),
    "TRANSLATION_Z": _ViewProperty("translationZ"),
    "SCALE_X": _ViewProperty("scaleX"),
    "SCALE_Y": _ViewProperty("scaleY"),
    "ROTATION": _ViewProperty("rotation"),
    "ROTATION_X": _ViewProperty("rotationX"),
    "ROTATION_Y": _ViewProperty("rotationY"),
    "X": _ViewProperty("x"),
    "Y": _ViewProperty("y"),
}


# ViewTreeObserver

class ViewTreeObserver:
    _java_name = "android.view.ViewTreeObserver"

    OnPreDrawListener = _interface("android.view.ViewTreeObserver$OnPreDrawListener", {"onPreDraw": True})
    OnGlobalLayoutListener = _interface("android.view.ViewTreeObserver$OnGlobalLayoutListener",
                                        {"onGlobalLayout": None})
    OnScrollChangedListener = _interface("android.view.ViewTreeObserver$OnScrollChangedListener",
                                         {"onScrollChanged": None})
    OnDrawListener = _interface("android.view.ViewTreeObserver$OnDrawListener", {"onDraw": None})
    OnWindowFocusChangeListener = _interface(
        "android.view.ViewTreeObserver$OnWindowFocusChangeListener", {"onWindowFocusChanged": None})
    OnGlobalFocusChangeListener = _interface(
        "android.view.ViewTreeObserver$OnGlobalFocusChangeListener", {"onGlobalFocusChanged": None})
    OnTouchModeChangeListener = _interface(
        "android.view.ViewTreeObserver$OnTouchModeChangeListener", {"onTouchModeChanged": None})

    def __init__(self, view=None):
        self._view = view
        self._listeners = {}

    def isAlive(self):
        return True

    def _add(self, kind, listener, method, *args):
        if listener is None:
            return
        bucket = self._listeners.setdefault(kind, [])
        if listener in bucket:
            return
        bucket.append(listener)

        # The desktop has no frame loop to observe: deliver one callback once
        # the view had a chance to be laid out, as Android does for the first
        # frame, unless the plugin removed the listener before that.
        def fire():
            if listener in self._listeners.get(kind, []):
                _call(listener, method, *args)
        _later(fire, 16)

    def _remove(self, kind, listener):
        bucket = self._listeners.get(kind, [])
        if listener in bucket:
            bucket.remove(listener)

    def addOnPreDrawListener(self, listener):
        self._add("pre_draw", listener, "onPreDraw")

    def removeOnPreDrawListener(self, listener):
        self._remove("pre_draw", listener)

    def addOnGlobalLayoutListener(self, listener):
        self._add("layout", listener, "onGlobalLayout")

    def removeOnGlobalLayoutListener(self, listener):
        self._remove("layout", listener)

    removeGlobalOnLayoutListener = removeOnGlobalLayoutListener

    def addOnDrawListener(self, listener):
        self._add("draw", listener, "onDraw")

    def removeOnDrawListener(self, listener):
        self._remove("draw", listener)

    def addOnScrollChangedListener(self, listener):
        self._listeners.setdefault("scroll", []).append(listener)

    def removeOnScrollChangedListener(self, listener):
        self._remove("scroll", listener)

    def addOnWindowFocusChangeListener(self, listener):
        self._listeners.setdefault("focus", []).append(listener)

    def removeOnWindowFocusChangeListener(self, listener):
        self._remove("focus", listener)

    def addOnGlobalFocusChangeListener(self, listener):
        self._listeners.setdefault("global_focus", []).append(listener)

    def removeOnGlobalFocusChangeListener(self, listener):
        self._remove("global_focus", listener)

    def addOnTouchModeChangeListener(self, listener):
        self._listeners.setdefault("touch_mode", []).append(listener)

    def removeOnTouchModeChangeListener(self, listener):
        self._remove("touch_mode", listener)

    def dispatchOnPreDraw(self):
        result = True
        for listener in list(self._listeners.get("pre_draw", [])):
            if _call(listener, "onPreDraw") is False:
                result = False
        return result

    def dispatchOnGlobalLayout(self):
        for listener in list(self._listeners.get("layout", [])):
            _call(listener, "onGlobalLayout")

    def __getattr__(self, item):
        if item.startswith("_"):
            raise AttributeError(item)
        return lambda *args, **kwargs: None


OnAttachStateChangeListener = _interface("android.view.View$OnAttachStateChangeListener", {
    "onViewAttachedToWindow": None, "onViewDetachedFromWindow": None})
OnLayoutChangeListener = _interface("android.view.View$OnLayoutChangeListener", {"onLayoutChange": None})
OnLongClickListener = _interface("android.view.View$OnLongClickListener", {"onLongClick": False})
OnFocusChangeListener = _interface("android.view.View$OnFocusChangeListener", {"onFocusChange": None})


def shims():
    animation = {
        "Animator": Animator,
        "AnimatorListenerAdapter": AnimatorListenerAdapter,
        "ValueAnimator": ValueAnimator,
        "ObjectAnimator": ObjectAnimator,
        "AnimatorSet": AnimatorSet,
        "TimeInterpolator": TimeInterpolator,
        "ArgbEvaluator": ArgbEvaluator,
        "FloatEvaluator": FloatEvaluator,
        "IntEvaluator": IntEvaluator,
    }
    view_animation = {
        "Interpolator": Interpolator,
        "BaseInterpolator": BaseInterpolator,
        "LinearInterpolator": LinearInterpolator,
        "AccelerateInterpolator": AccelerateInterpolator,
        "DecelerateInterpolator": DecelerateInterpolator,
        "AccelerateDecelerateInterpolator": AccelerateDecelerateInterpolator,
        "OvershootInterpolator": OvershootInterpolator,
        "AnticipateInterpolator": AnticipateInterpolator,
        "AnticipateOvershootInterpolator": AnticipateOvershootInterpolator,
        "BounceInterpolator": BounceInterpolator,
        "CycleInterpolator": CycleInterpolator,
        "PathInterpolator": PathInterpolator,
    }
    androidx = {
        "FastOutSlowInInterpolator": FastOutSlowInInterpolator,
        "FastOutLinearInInterpolator": FastOutLinearInInterpolator,
        "LinearOutSlowInInterpolator": LinearOutSlowInInterpolator,
    }
    return {
        "android.animation": animation,
        "android.view.animation": view_animation,
        "androidx.interpolator.view.animation": androidx,
        "androidx.core.view.animation": {"PathInterpolatorCompat": _PathInterpolatorCompat},
        "android.view": {"ViewTreeObserver": ViewTreeObserver},
        "org.telegram.ui.Components": {"CubicBezierInterpolator": CubicBezierInterpolator},
    }


class _PathInterpolatorCompat:
    _java_name = "androidx.core.view.animation.PathInterpolatorCompat"

    @staticmethod
    def create(*args):
        return PathInterpolator(*args)
