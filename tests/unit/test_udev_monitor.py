import unittest

from ituna.devices.services.udev_monitor import UdevEventMonitor


class UdevEventMonitorTests(unittest.TestCase):
    def test_recognizes_kernel_device_add_and_remove_events(self) -> None:
        output = (
            "monitor will print the received events.\n"
            "UDEV  [123.456] add /devices/pci0000/usb1/1-2 (usb)\n"
            "UDEV  [124.456] remove /devices/pci0000/usb1/1-2 (usb)\n"
        )

        self.assertTrue(UdevEventMonitor.contains_device_event(output))

    def test_ignores_monitor_headers_and_unrelated_output(self) -> None:
        output = (
            "monitor will print the received events.\n"
            "KERNEL  [123.456] add /devices/pci0000/usb1/1-2 (usb)\n"
            "some diagnostic output\n"
        )

        self.assertFalse(UdevEventMonitor.contains_device_event(output))


if __name__ == "__main__":
    unittest.main()
