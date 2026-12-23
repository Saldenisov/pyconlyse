"""Vendor PS90 calls used with the native DLL and its TCP adapter."""

import ctypes
from time import sleep
from typing import Tuple, Union

from DeviceServers.motion.owis.motion_result import MOTION_NOT_DISPATCHED, MOTION_UNCONFIRMED
from DeviceServers.motion.owis.ps90_tcp_adapter import (
    GO_CANCELLED,
    GO_NOT_DISPATCHED,
    GO_UNCONFIRMED,
    _PS90TcpAdapter,
)
from utilities.tools.decorators import development_mode

dev_mode = False
# Delay required by ps90.dll between selected calls.
time_ps_delay = 0.005


class PS90VendorCalls:
    """Marshal PS90 calls and decode their results for the device server."""

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _connect_ps90(
        self,
        control_unit: int,
        interface: int,
        port: int,
        baudrate: int,
        par3=0,
        par4=0,
        par5=0,
        par6=0,
    ) -> Tuple[Union[bool, str]]:
        """Long PS90_Connect (long Index, long Interface, long p1, long p2, long p3, long p4, long p5, long p6)
        Description
        open interface and connect to PS 90. Serial interface (communication via USB or serial com_port)
        The application software can access this interface in the same way as it would access a standard serial com_port (COM). The parameters for Baudrate, Parity, Databits and Stopbits are predefined (9600, no parity, 8 databits, 1 stopbit).

        Example:
        Open COM3 and connect to PS 90 (Index=1):
        long error = PS90_Connect(1, 0, 3, 9600, 0, 0, 0, 0);
        :param control_unit: Index control unit index 1–10 (default=1, range=1...20)  11...20 – debug mode 1...10 – standard mode
        :param interface: Interface define interface (default=0) USB or serial com_port (=0)
        :param com_port or p1: p1 define COM com_port (default=1 – COM1, range=0...255)
        :param baudrate or p2: p2 define request mode for communication (default=9600) 115200 – fast read (all bytes, fast check) 19200 – fast read (all bytes, slow check)  9600* – standard read (byte-by-byte)
        :param par3: p3 define delay value (=20+x) for serial communication (default=20 ms)
        :param par4: p4 system value (default=0) 10 – without check 0* – with check (firmware, terminal mode, clear error)
        :param par5: p5 system value (default=0) 10 – with com_port flush  0* – without com_port flush
        :param par6: p6 system value (default=0) 5 – reconnect for every message  0* – without reconnect

        :return: 0 – function was successful 1...9 – error
        1 function error (invalid parameters)
        3 invalid serial com_port (com_port is not found)
        4 access react_denied (com_port is busy)
        5 no response from control unit (check cable, connection or reset control unit)
        8 no connection to modbus/tcp
        9 no connection to tcp/ip socket

        """
        control_unit = ctypes.c_long(control_unit)
        interface = ctypes.c_long(int(interface))
        port = ctypes.c_long(int(port))
        baudrate = ctypes.c_long(int(baudrate))
        par3 = ctypes.c_long(par3)
        par4 = ctypes.c_long(par4)
        par5 = ctypes.c_long(par5)
        par6 = ctypes.c_long(par6)
        # res x -1 is according official documentation
        sleep(time_ps_delay)
        res = (
            self.lib.PS90_Connect(
                control_unit, interface, port, baudrate, par3, par4, par5, par6
            )
            * -1
        )
        return res == 0, self._error_OWIS_ps90(res, 0)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _connect_simple_ps90(
        self, control_unit=1, ser_num=""
    ) -> Tuple[Union[bool, str]]:
        r"""Long PS90_SimpleConnect (long Index, const char* pszSerNum)
        Description
        find control unit with the specified serial number and connect to it.
        Serial interface (communication via USB or serial com_port)
        The application software can access this interface in the same way as it would access a standard serial com_port (COM). The parameters for Baudrate, Parity, Databits and Stopbits are predefined (9600, no parity, 8 databits, 1 stopbit).
        The software handshake character is CR.
        Ethernet interface (communication via Com-Server)
        As Com-Server the OWIS software tool “OWISerialServer.exe” may be used (..\OWISoft\Application\system). Alternatively, you can use other commercial products (hardware/software). The application software can access this interface via Windows TCP socket: special communication for OWIS software (command + delay). The software handshake character is CR.

        Example:
        Find control unit and connect to it (empty string, COMx):
        long error = PS90_SimpleConnect(1, “”);
        :param control_unit: Index control unit index 1-10 (default=1, range=1...20)
                             11...20 – debug mode
                             1...10 – standard mode
        :param ser_num: pszSerNum control unit serial number (default=empty string)
                       USB or serial com_port
                       empty string – the first found control unit is connected;
                       “12345678” – control unit with the specified serial number is connected;
                       Ethernet interface
                       “net” – control unit is connected to the Com-Server (local application) by the first found local IP address and com_port number 1200.
        :return: 0 – function was successful
                 1...9 – error
                 1 function error (invalid parameters)
                 5 no response from control unit (check cable, connection or reset control unit)
                 7 control unit with the specified serial number is not found
                 9 no connection to tcp/ip socket

        """
        control_unit = ctypes.c_long(control_unit)
        ser_num = ctypes.c_char_p(ser_num)
        sleep(time_ps_delay)
        res = (
            self.lib.PS90_SimpleConnect(control_unit, ser_num) * -1
        )  # *-1 is according official documentation
        return res == 0, self._error_OWIS_ps90(res, 0)

    def _convert_axis_state_format_ps90(self, axis_state_OWIS: int) -> int:
        """Converts OWIS controller axis state to the used for stpmtr_controller
        :param axis_state_OWIS: 0     axis is not active
                                1     axis is not initialized
                                2     axis is switched off
                                3     axis is active and initialized and switched on
        :return: 0 - axis is not initialized, 1 - is active
        """
        if axis_state_OWIS in [0, 1, 2]:
            return 0
        if axis_state_OWIS == 3:
            return 1
        return 0

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _disconnect_ps90(self, control_unit: int) -> Tuple[Union[bool, str]]:
        """Long PS90_Disconnect (long Index)
        Description
        disconnect PS 90
        Example
        Disconnect a control unit (Index=1):
        long error = PS90_Disconnect(1);
        :param control_unit: Index control unit index (1-10)
        :return:  0 – function was successful -1 – function error

        """
        control_unit = ctypes.c_long(control_unit)
        sleep(time_ps_delay)
        res = self.lib.PS90_Disconnect(control_unit)
        return res == 0, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _free_switch_ps90(
        self, control_unit: int, axis: int
    ) -> Tuple[Union[bool, str]]:
        """Long PS90_FreeSwitch (long Index, long AxisId)
        Description
        release active limit switches of an axis.
        After an axis has driven into a limit switch, it can release a limit switch with this function. This is valid only for released axes. Besides, the direction of the movement is selected automatically, depending on whether a positive or negative limit switch is activated.

        Example:
        Release active limit switches of an axis of the control unit (Index=1, Axis=1):
        long error = PS90_SetLimitSwitch(1,1,15);
        error = PS90_SetLimitSwitchMode(1,1,15);
        long state = PS90_GetSwitchState(1,1);
        if( state & 15 ) error = PS90_FreeSwitch(1,1);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :return: 0 – function was successful
                -1 – function error
                -2 – communication error
                -3 – syntax error
                -4 – axis in wrong state

        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        sleep(time_ps_delay)
        res = self.lib.PS90_FreeSwitch(control_unit, axis)
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _get_connection_info(self, control_unit: int) -> Tuple[Union[bool, str]]:
        """Synopsis
        long PS90_GetConnectInfo (long Index, char* pszBuffer, long Length, long Mode)
        Description
        read connecting configuration
        Parameters
        Index control unit index (1-10)
        pszBuffer address of buffer for reading
        Length length of the buffer
        Mode mode (default=0, range=0...3)
        0 – connecting configuration
        1 – connecting configuration (short format)
        2 – last transferred data
        3 – connecting state (online or offline)

        Returns
        -------
        length of the string
        Example
        Read a connecting configuration for the control unit (Index=1):
        char szString[50];
        long len = PS90_GetConnectInfo(1, szString, 50, 0);
        long error = PS90_GetReadError(1);

        """

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _get_serial_number_ps90(self, control_unit: int) -> Tuple[Union[bool, str]]:
        """Synopsis
                    long PS90_GetSerNumber (long Index, char* pszBuffer, long Length)


        Description
        read serial number of the control unit


        Parameters
        ----------
        Index control unit index (1-10)
        pszBuffer address of the buffer for reading
        Length length of the buffer



        Returns
        -------
        length of the string


        Example
        Read serial number of the control unit (Index=1):
        char szString[25];
        long len = PS90_GetSerNumber(1, 1, szString, 25);
        long error = PS90_GetReadError(1);

        """
        read_error = self.__get_read_error_ps90
        buf = ctypes.create_string_buffer(25)
        control_unit_c = ctypes.c_long(control_unit)
        try:
            self.lib.PS90_GetSerNumber(control_unit_c, buf, 25)
            error = read_error(control_unit)
            if error != 0:
                return -1
            result = buf.value.decode("utf-8", errors="ignore").strip()
            if not result:
                return -1
            return int(result)
        except Exception:
            return -1

    @development_mode(dev=dev_mode, with_return=(3, "DEV MODE"))
    def _get_axis_state_ps90(
        self, control_unit: int, axis: int
    ) -> Tuple[Union[int, bool, str]]:
        """Long PS90_GetAxisState (long Index, long AxisId)
        Description
        read axis state
        Example
            Read axis state of the control unit (Index=1, Axis=1):
            long ready = PS90_GetAxisState(1,1);
            long error = PS90_GetReadError(1);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId=0 read state of all axes AxisId=1...9 read state of an axis
        :return: AxisId Value Meaning
                 0      0     any axis is not active
                        1     any axis is not initialized
                        2     any axis is switch off
                        3     all axes are active and initialized and switched on
                1...9   0     axis is not active
                        1     axis is not initialized
                        2     axis is switched off
                        3     axis is active and initialized and switched on
        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        sleep(time_ps_delay)
        res = self.lib.PS90_GetAxisState(control_unit, axis)
        error = self.__get_read_error_ps90(control_unit)
        if error != 0:
            res = False
        return res, self._error_OWIS_ps90(error, 1)

    @development_mode(dev=dev_mode, with_return=(0.0, "DEV MODE"))
    def _get_target_ex_ps90(
        self, control_unit: int, axis: int
    ) -> Tuple[Union[float, bool, str]]:
        """Double PS90_GetTargetEx (long Index, long AxisId)
        Description
        read target position or distance of an axis (values in selected unit)

        Parameters
        ----------
        Index control unit index (1-10)
        AxisId axis number (1...9)
        Example
        Read target position or distance of an axis of the control unit (Index=1, Axis=1):
        long error = PS90_SetCalcResol(1,1,0.0001);
        double dValue = PS90_GetTargetEx(1,1);
        error = PS90_GetReadError(1);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :return: target position or distance (values in selected unit)


        """
        if not control_unit:
            control_unit = self.control_unit_id
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        res = self.lib.PS90_GetTargetEx(control_unit, axis) / 10000
        sleep(time_ps_delay)
        error = self.__get_read_error_ps90(control_unit)
        if error != 0:
            res = False
        return res, self._error_OWIS_ps90(error, 1)

    @development_mode(dev=dev_mode, with_return=(0.0, "DEV MODE"))
    def _get_pos_ex_ps90(
        self, control_unit: int, axis: int
    ) -> Tuple[Union[float, bool, str]]:
        """Double PS90_GetPositionEx (long Index, long AxisId)
        Description
        read current value of a position counter of an axis (values in selected unit)

        Example:
        Read current position of an axis of the control unit (Index=1, Axis=1):
        long error = PS90_SetCalcResol(1,1,0.0001);
        double dValue = PS90_GetPositionEx(1,1);
        error = PS90_GetReadError(1);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :return: value of the current position (values in selected unit) or False if error

        """
        if not control_unit:
            control_unit = self.control_unit_id
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        pitch = self._delay_lines_parameters[axis]["pitch"]
        axis = ctypes.c_long(axis)
        sleep(time_ps_delay)
        res = self.lib.PS90_GetPosition(control_unit, axis) / 10000 * pitch
        error = self.__get_read_error_ps90(control_unit)
        if error != 0:
            res = False
        error = self._error_OWIS_ps90(error, 1)
        return res, error

    @development_mode(dev=dev_mode, with_return=(0.0, "DEV MODE"))
    def _get_target_mode_ps90(
        self, control_unit: int, axis: int
    ) -> Tuple[Union[float, bool, str]]:
        """Description
        read target mode of an axis
        Parameters
        Index control unit index (1-10)
        AxisId axis number (1...9)

        Returns:
        0 – relative positioning (target value is distance)
        1 – absolute positioning (target value is target position)

        Example:
        Read target mode of an axis of the control unit (Index=1, Axis=1):
        long mode = PS90_GetTargetMode(1,1);
        long error = PS90_GetReadError(1);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)

        """
        if not control_unit:
            control_unit = self.control_unit_id
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        sleep(time_ps_delay)
        res = self.lib.PS90_GetTargetMode(control_unit, axis)
        error = self.__get_read_error_ps90(control_unit)
        if error != 0:
            res = False
        return res, self._error_OWIS_ps90(error, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _go_target_ps90(self, control_unit: int, axis: int, *, before_dispatch=None) -> Tuple[Union[bool, str]]:
        """Long PS90_GoTarget (long Index, long AxisId)
        Description
        start positioning of an axis.
        The axis goes to a new target position or a distance either in the trapezoidal or S-curve profile. This is valid only for released axes.

        Example:
        Drive an axis of the control unit (Index=1, Axis=1) to a target in trapezoidal profile:
        long error = PS90_SetPosMode(1,1,0);
        error = PS90_SetTargetMode(1,1,1);
        error = PS90_SetTarget(1,1,0);
        error = PS90_GoTarget(1,1);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :return: 0 – function was successful
                -1 – function error
                -2 – communication error
                -3 – syntax error
                -4 – axis in wrong state

        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        lib = self.lib
        sleep(time_ps_delay)
        if self.lib is not lib:
            return False, f"{MOTION_NOT_DISPATCHED}: transport changed before PGO"
        if isinstance(lib, _PS90TcpAdapter):
            res = lib.PS90_GoTarget(control_unit, axis, before_dispatch=before_dispatch)
            if res == GO_NOT_DISPATCHED:
                return False, f"{MOTION_NOT_DISPATCHED}: initial position unavailable"
            if res == GO_CANCELLED:
                return False, f"{MOTION_NOT_DISPATCHED}: cancelled before PGO"
            if res == GO_UNCONFIRMED:
                return False, f"{MOTION_UNCONFIRMED}: PGO may have reached the controller"
        else:
            if before_dispatch is not None:
                try:
                    allowed = before_dispatch()
                except Exception:
                    allowed = False
                if not allowed:
                    return False, f"{MOTION_NOT_DISPATCHED}: cancelled before PGO"
            try:
                res = lib.PS90_GoTarget(control_unit, axis)
            except Exception:
                return False, f"{MOTION_UNCONFIRMED}: native GoTarget call failed"
            if res == -2:
                return False, f"{MOTION_UNCONFIRMED}: native GoTarget communication error"
        return res == 0, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def __get_read_error_ps90(self, control_unit: int) -> int:
        if not isinstance(control_unit, ctypes.c_long):
            control_unit = ctypes.c_long(control_unit)
        sleep(time_ps_delay)
        res = self.lib.PS90_GetReadError(control_unit)
        return res

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _motor_init_ps90(self, control_unit: int, axis: int) -> Tuple[Union[bool, str]]:
        """Long PS90_MotorInit (long Index, long AxisId)
        Description
        initialize an axis and switch on.
        With this function the axis is completely initialized and afterwards is with a current and with active positioning regulator.
        It must be executed after the turning on of the control unit, so that the axis can be moved afterwards with the commands REF, PGO, VGO etc.
        Before the following parameters must have been set: limit switch mask and polarity, start regulator parameters.

        Example:
        Initialize an axis of the control unit (Index=1, Axis=1) and switch on:
        long error = PS90_MotorInit(1,1);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :return: 0 – function was successful
                -1 – function error
                -2 – communication error
                -3 – syntax error

        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        sleep(time_ps_delay)
        res = self.lib.PS90_MotorInit(control_unit, axis)
        return True if res == 0 else False, self._error_OWIS_ps90(
            res, 1, f"Motor of axis {axis} is initialized"
        )

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _motor_on_ps90(self, control_unit: int, axis: int) -> Tuple[Union[bool, str]]:
        """Long PS90_MotorOn (long Index, long AxisId)
        Description
        switch an axis on.
        With this function the axis, after the motor was switched off, is switched on again and afterwards is with a current and with active positioning regulator.

        Example:
        Switch an axis of the control unit (Index=1, Axis=1) on:
        long error = PS90_MotorOff(1,1);
        error = PS90_MotorOn(1,1);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :return: 0 – function was successful
                -1 – function error
                -2 – communication error
                -3 – syntax error

        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        sleep(time_ps_delay)
        res = self.lib.PS90_MotorOn(control_unit, axis)
        return True if res == 0 else False, self._error_OWIS_ps90(
            res, 1, f"Motor of axis {axis} is on."
        )

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _motor_off_ps90(self, control_unit: int, axis: int) -> Tuple[Union[bool, str]]:
        """Long PS90_MotorOff (long Index, long AxisId)
        Description
        switch an axis off.
        With this function the position regulator is deactivated and the power amplifier is switched off.

        Example:
        Switch an axis of the control unit (Index=1, Axis=1) off:
        long error = PS90_MotorOff(1,1);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :return: 0 – function was successful
                -1 – function error
                -2 – communication error
                -3 – syntax error

        """
        control_unit = ctypes.c_int(control_unit)
        axis = int(axis)
        axis = ctypes.c_int(axis)
        sleep(time_ps_delay)
        res = self.lib.PS90_MotorOff(control_unit, axis)
        return True if res == 0 else False, self._error_OWIS_ps90(
            res, 1, f"Motor of axis {axis} is off."
        )

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _stop_axis_ps90(self, control_unit: int, axis: int) -> Tuple[Union[bool, str]]:
        """Long PS90_Stop (long Index, long AxisId)
        Description
        stop movement of an axis.
        Any active movement of an axis is terminated. The axis is stopped with the programmed brake ramp and stands still.

        Example:
        Stop movement of an axis of the control unit (Index=1, Axis=1):
        long error = PS90_Stop(1,1);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :return:  0 – function was successful -1 – function error -2 – communication error -3 – syntax error

        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        res = self.lib.PS90_Stop(control_unit, axis)
        return True if res == 0 else False, self._error_OWIS_ps90(
            res, 1, f"Axis {axis} movement is stopped."
        )

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _set_limit_min_ps90(
        self, control_unit: int, axis: int, value: float
    ) -> Tuple[Union[bool, str]]:
        """Long PS90_SetLimitMinEx (long Index, long AxisId, double dValue)
        Description
        set negative limit position of an axis (values in selected unit).
        This limit position is evaluated with moving in negative direction.

        Example:
        Set negative limit position of an axis of the control unit (Index=1, Axis=1):
        long error = PS90_SetCalcResol(1,1,0.0001);
        error = PS90_SetLimitMinEx(1,1,10.0);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :param value: dValue negative limit position (values in selected unit)
        :return: 0 – function was successful
                -1 – function error
                -2 – communication error
                -3 – syntax error

        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        value = ctypes.c_double(value)
        sleep(time_ps_delay)
        res = self.lib.PS90_SetLimitMinEx(control_unit, axis, value)
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _set_limit_max_ps90(
        self, control_unit: int, axis: int, value: float
    ) -> Tuple[Union[bool, str]]:
        """Long PS90_SetLimitMinEx (long Index, long AxisId, double dValue)
        Description
        set negative limit position of an axis (values in selected unit).
        This limit position is evaluated with moving in negative direction.

        Example:
        Set positive limit position of an axis of the control unit (Index=1, Axis=1):
        long error = PS90_SetCalcResol(1,1,0.0001);
        error = PS90_SetLimitMaxEx(1,1,50.0);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :param value: dValue negative limit position (values in selected unit)
        :return: 0 – function was successful
                -1 – function error
                -2 – communication error
                -3 – syntax error

        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        value = ctypes.c_double(value)
        sleep(time_ps_delay)
        res = self.lib.PS90_SetLimitMaxEx(control_unit, axis, value)
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _set_position_ex_ps90(
        self, control_unit: int, axis: int, pos: float
    ) -> Tuple[Union[bool, str]]:
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        pos = ctypes.c_double(pos)
        res = self.lib.PS90_SetPositionEx(control_unit, axis, pos)
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _set_pos_mode_ps90(
        self, control_unit: int, axis: int, mode: int
    ) -> Tuple[Union[bool, str]]:
        """Long PS90_SetPosMode (long Index, long AxisId, long Mode)
        Description
        set positioning mode of an axis
        Example
        Set positioning mode of an axis of the control unit (Index=1, Axis=1, trapezoidal profile):
        long error = PS90_SetPosMode(1,1,0);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :param mode: Mode positioning mode Mode=0 trapezoidal profile Mode=1 S-curve profile
        :return: 0 – function was successful -1 – function error -2 – communication error -3 – syntax error
        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        mode = ctypes.c_long(mode)
        sleep(time_ps_delay)
        res = self.lib.PS90_SetPosMode(control_unit, axis, mode)
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _set_pos_velocity_ps90(
        self, control_unit: int, axis: int, value: float
    ) -> Tuple[Union[bool, str]]:
        """Long PS90_SetPosFEx (long Index, long AxisId, double dValue)
        Description
        set positioning velocity of an axis (values in selected unit).
        It is used for a trapezoidal and a S-curve profile.
        velocity = unit/s
        Example
        Set positioning velocity of an axis of the control unit (Index=1, Axis=1):
        long error = PS90_SetCalcResol(1,1,0.0001);
        error = PS90_SetPosFEx(1,1,10.0);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :param speed: dValue positioning velocity (values in selected unit)
        :return: 0 – function was successful
                -1 – function error
                -2 – communication error
                -3 – syntax error
        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        value = ctypes.c_double(value)
        sleep(time_ps_delay)
        res = self.lib.PS90_SetPosFEx(control_unit, axis, value)
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _set_stage_attributes_ps90(
        self,
        control_unit: int,
        axis: int,
        pitch: float,
        inc_rev: int,
        gear_ratio: float,
    ) -> Tuple[Union[bool, str]]:
        """Long PS90_SetStageAttributes (long Index, long AxisId, double dPitch, long IncRev, double dRatio)
        Description
        set stage attributes for an axis.
        The control unit uses for positioning of the axes internal values (increments). To allow the positioning in other units (e.g., for linear measuring stages - mm, µm, for rotary measuring stages - degrees, mrad etc.), these parameters should be defined. Then one is able to use the extended functions (...Ex) with a desired unit. The specified values are converted internally into increments. The movement of the slide per spindle revolution (pitch) is specified in a desired unit (e.g., 1 mm), as the first parameter for linear measuring stages. With rotary measuring stages a revolution of the rotary table is specified in a desired unit (e.g., 360 degrees). The number of the increments per motor revolution is defined as the second parameter. With the step motors it is the number of the full steps per revolution (e.g., 200). If a motor with the encoder is controlled, it is the number of the increments per revolution (e.g., encoder with 4-fold evaluation: encoder lines number x 4 = 500x4). The whole gear reduction ratio specified as the third parameter.

        Example:
        Define stage attributes of the control unit (Index=1, Axis=1)
        (linear measuring stage + servo motor with encoder: pitch = 1.0 mm, pulses/rev = 2000, ratio =1.0):
        long error = PS90_SetStageAttributes(1,1,1.0,2000,1.0);
        double dValue = PS90_GetPositionEx(1,1);
        Define stage attributes of the control unit (Index=1, Axis=2)
        (rotary measuring stage + step motor without encoder: revolution = 360.0 degrees, full steps/rev = 200, ratio =180.0):
        error = PS90_SetStageAttributes(1,2,360.0,200,180.0);
        dValue = PS90_GetPositionEx(1,2);
        :param control_unit:Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :param pitch: dPitch pitch
        :param inc_rev: IncRev pulses/steps per motor revolution
        :param gear_ratio: dRatio gear reduction ratio
        :return: 0 – function was successful
                -1 – function error

        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        pitch = ctypes.c_double(pitch)
        inc_rev = ctypes.c_long(int(inc_rev))
        gear_ratio = ctypes.c_double(gear_ratio)
        sleep(time_ps_delay)
        res = self.lib.PS90_SetStageAttributes(
            control_unit, axis, pitch, inc_rev, gear_ratio
        )
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _set_target_mode_ps90(
        self, control_unit: int, axis: int, mode: int
    ) -> Tuple[Union[bool, str]]:
        """Long PS90_SetTargetMode (long Index, long AxisId, long Mode)
        Description
        set target mode of an axis
        Example
        Set target mode of the control unit (Index=1, Axis=1) for relative positioning:
        long error = PS90_SetTargetMode(1,1,0);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :param mode: Mode target mode Mode=0 relative positioning (target value is distance) Mode=1 absolute positioning (target value is target position)
        :return: 0 – function was successful
                -1 – function error
                -2 – communication error
                -3 – syntax error
        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        mode = ctypes.c_long(mode)
        sleep(time_ps_delay)
        res = self.lib.PS90_SetTargetMode(control_unit, axis, mode)
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _set_target_ps90(
        self, control_unit: int, axis: int, value: int
    ) -> Tuple[Union[bool, str]]:
        """Long PS90_SetTarget (long Index, long AxisId, long Value)
        Description
        set target position or distance of an axis (values in increments).
        The definition depends on the target mode. The sign determines the positioning direction.

        Example:
        Set distance of an axis of the control unit (Index=1, Axis=1):
        long error = PS90_SetTargetMode(1,1,0);
        error = PS90_SetTarget(1,1,100);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1…9)
        :param value: Value target position or distance (values in increments)
        :return: 0 – function was successful
                -1 – function error
                -2 – communication error
                -3 – syntax error

        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        value = ctypes.c_long(value)
        sleep(time_ps_delay)
        res = self.lib.PS90_SetTarget(control_unit, axis, value)
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _set_target_ex_ps90(
        self, control_unit: int, axis: int, value: float
    ) -> Tuple[Union[bool, str]]:
        """Long PS90_SetTargetEx (long Index, long AxisId, double dValue)
        Description
        set target position or distance of an axis (values in selected unit).
        The definition depends on the target mode. The sign determines the positioning direction.

        Example:
        Set distance of an axis of the control unit (Index=1, Axis=1):
        long error = PS90_SetCalcResol(1,1,0.0001);
        error = PS90_SetTargetMode(1,1,0);
        error = PS90_SetTargetEx(1,1,10.0);
        :param control_unit: Index control unit index (1-10)
        :param axis: AxisId axis number (1...9)
        :param value: dValue target position or distance (values in selected unit)
        :return: 0 – function was successful
                -1 – function error
                -2 – communication error
                -3 – syntax error

        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        value = ctypes.c_double(value)
        sleep(time_ps_delay)
        res = self.lib.PS90_SetTargetEx(control_unit, axis, value)
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _set_drive_current_ex_ps90(self, control_unit: int, axis: int, value: float):
        """Synopsis
        long PS90_SetDriveCurrent (long Index, long AxisId, long Value)

        Description
        set drive current for an axis (values in percent).
        For step motor axes (Open Loop) it is an adjustable current. For dc servo motor axes (DC-Brush) it is an adjustable current limiting. For BLDC and step motor axes (Closed Loop) it is an adjustable current limiting. For step motor axes the maximum current will be defined with the function “PS90_SetCurrentLevel” (low – 2.4 A, high – 5.45 A). A maximum allowed current is 3.6 A. Therefore the maximum value for high current level is 66 percent.
        For dc servo motor axes the maximum current limiting is defined (12 A). The function “PS90_SetCurrentLevel” has no effect.
        For BLDC and step motor axes (Closed Loop) the maximum current limiting is defined (6 A). The function “PS90_SetCurrentLevel” has no effect.

        Parameters
        ----------
        Index control unit index (1-10)
        AxisId axis number (1...9)
        Value drive current (values in percent)

        Returns
        -------
         0 – function was successful
        -1 – function error
        -2 – communication error
        -3 – syntax error


        Example
        Set drive current of the control unit (Index=1, Axis=1):
        long error = PS90_SetDriveCurrent(1,1,50);

        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        value = ctypes.c_long(int(round(value)))
        sleep(time_ps_delay)
        res = self.lib.PS90_SetDriveCurrent(control_unit, axis, value)
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _set_hold_current_ex_ps90(self, control_unit: int, axis: int, value: float):
        """Synopsis
        long PS90_SetHoldCurrent (long Index, long AxisId, long Value)

        Description
        set hold current for an axis (values in percent).
        This setting is valid only for step motor axes (Open Loop). The maximum current will be defined with the
        function \u201cPS90_SetCurrentLevel\u201d (low \u2013 2.4 A, high \u2013 5.45 A). A maximum allowed current is 3.6 A.
        Therefore the maximum value for high current level is 66 percent.

        Parameters
        ----------
        Index control unit index (1-10)
        AxisId axis number (1...9)
        Value hold current (values in percent)

        Returns
        -------
         0 \u2013 function was successful
        -1 \u2013 function error
        -2 \u2013 communication error
        -3 \u2013 syntax error


        Example
        Set hold current of the control unit (Index=1, Axis=1):
        long error = PS90_SetHoldCurrent(1,1,30);

        """
        control_unit = ctypes.c_long(control_unit)
        axis = int(axis)
        axis = ctypes.c_long(axis)
        value = ctypes.c_long(int(round(value)))
        sleep(time_ps_delay)
        res = self.lib.PS90_SetHoldCurrent(control_unit, axis, value)
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(True, "DEV MODE"))
    def _set_current_level_ps90(self, control_unit: int, axis: int, level: int):
        """long PS90_SetCurrentLevel (long Index, long AxisId, long Value)

        Set current level for a step motor axis.
        Value 0 = low level (max 2.4 A), 1 = high level (max 5.45 A, capped at 66% = 3.6 A).
        """
        control_unit = ctypes.c_long(control_unit)
        axis = ctypes.c_long(int(axis))
        level = ctypes.c_long(int(level))
        sleep(time_ps_delay)
        res = self.lib.PS90_SetCurrentLevel(control_unit, axis, level)
        return True if res == 0 else False, self._error_OWIS_ps90(res, 1)

    @development_mode(dev=dev_mode, with_return=(0, "DEV MODE"))
    def _get_current_level_ps90(self, control_unit: int, axis: int):
        """long PS90_GetCurrentLevel (long Index, long AxisId)

        Get current level for a step motor axis.
        Returns 0 = low level, 1 = high level.
        """
        control_unit = ctypes.c_long(control_unit)
        axis = ctypes.c_long(int(axis))
        sleep(time_ps_delay)
        res = self.lib.PS90_GetCurrentLevel(control_unit, axis)
        return res, self._error_OWIS_ps90(min(res, 0), 1)

    def _error_OWIS_ps90(self, code: int, type: int, user_def="") -> str:
        """:param code: <=0
        :param type: 0 for Connection error codes, 1 for Function error codes
        :return: error as string
        """
        errors_connections = {
            0: "no error",
            -1: "function error",
            -3: "invalid serial com_port (com_port is not found)",
            -4: "access react_denied  (com_port is busy)",
            -5: "no response from control unit",
            -7: "control unit with the specified serial number is not found",
            -8: "no connection to modbus/tcp",
            -9: "no connection to tcp/ip socket",
        }
        errors_functions = {
            0: "no error",
            -1: "function error",
            -2: "communication error",
            -3: "syntax error",
            -4: "axis is in wrong state",
            -9: "OWISid chip is not found",
            -10: "OWISid parameter is empty (not defined)",
        }
        if code > 0:
            return "Wrong code number"
        if type not in [0, 1]:
            return "Wrong type of error"
        if type == 0 and code not in errors_connections:
            return "Wrong code number"
        if type == 1 and code not in errors_functions:
            return "Wrong code number"
        if code != 0:
            return errors_connections[code] if type == 0 else errors_functions[code]
        return user_def
