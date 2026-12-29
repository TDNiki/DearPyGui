#pragma once
#include "mvPyUtils.h"
#include <memory>
enum class mvAppItemType;
namespace dnd {
struct Binding;
using Slot = std::shared_ptr<Binding>;
struct Change { bool update=false; Slot next; };
bool supported(mvAppItemType);
bool hasFields(PyObject*) noexcept;
void arguments(std::vector<mvPythonDataElement>&);
bool prepare(mvAppItemType, const Slot&, PyObject*, Change&) noexcept;
void commit(Slot&, Change&) noexcept;
void deleted(Slot&) noexcept;
bool describe(mvAppItem&, PyObject*) noexcept;
PyObject* command(PyObject*, PyObject*);
PyObject* version(PyObject*, PyObject*);
PyObject* status(PyObject*, PyObject*);
void beginFrame() noexcept;
void capture(mvAppItem&, bool container=false) noexcept;
void publish() noexcept;
void dispatch() noexcept;
bool takeManualDrop() noexcept;
PyObject* manual(PyObject* regular);
void reset() noexcept;
void wakePending() noexcept;
bool canDestroy() noexcept;
void shutdown() noexcept;
#ifdef _WIN32
void shown(void*) noexcept;
void sync() noexcept;
bool message(unsigned msg) noexcept;
bool deferClose() noexcept;
bool inside() noexcept;
#endif
}
