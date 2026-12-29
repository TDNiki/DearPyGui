#pragma once
#include <Python.h>

class mvAppItem;

namespace plots {
PyObject* stream(const char* operation, PyObject* args);
void stream_start();
void stream_stop();
void stream_reset();

// The following hooks are called with the item registry locked.
bool stream_bound(mvAppItem* item);
bool stream_revision(mvAppItem* item, unsigned long long& revision);
bool stream_validate(mvAppItem* item, PyObject* kwargs);
bool stream_set(mvAppItem* item);
PyObject* stream_value(mvAppItem* item);
void stream_deleted(mvAppItem* item);
bool stream_plot(mvAppItem& item);
}
