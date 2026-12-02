import copy
import logging
logger = logging.getLogger(__name__)
import operator
import socket
from sys import platform
from typing import Optional, List

from quarchpy.config_files.quarch_config_parser import return_module_type_list
from quarchpy.user_interface import *
from quarchpy.user_interface import User_interface

try:
    from quarchpy.connection_specific.connection_USB import importUSB
except:
    printText("System Compatibility issue - Is your Python architecture consistent with the Operating System?")
    pass
from quarchpy.device import quarchDevice, quarchArray
from quarchpy.device.device_network_info import DeviceNetworkInfo
from quarchpy.device.packet_processing import decode_locate_packet
from quarchpy.device.device_info import DeviceInfo, is_set
from quarchpy.device.firmware_check import (Catalogue, UNKNOWN, UPDATE_AVAILABLE, check_for_updates,
    status_symbol)
from quarchpy.connection_specific.connection_Serial import serialList, serial
from quarchpy.device.quarchArray import isThisAnArrayController
from quarchpy.connection_specific.connection_USB import TQuarchUSB_IF
from quarchpy.connection_specific import connection_ReST, connection_TCP
from quarchpy.connection_specific.mDNS import MyListener

'''
Merge two dictionaries and return the result
'''


def mergeDict(x, y):
    if y is None:
        return x
    else:
        merged = x.copy()
        merged.update(y)
        return merged


'''
Scan for Quarch modules across all available COM ports
'''


def list_serial(debugPrint=False):
    serial_ports = serialList.comports()
    serial_modules = dict()

    for i in serial_ports:
        # Bluetooth RFCOMM ports are never Quarch modules and can block for several seconds each
        # when opened.  The timeouts below only cover read/write, not the port open, so skip them.
        if "BTHENUM" in str(i[2]).upper():
            logger.debug("Skipping Bluetooth serial port: " + str(i))
            continue
        logger.debug("Scanning for Quarch devices on: " + str(i))
        try:
            ser = serial.Serial(i[0], 19200, timeout=0.5, write_timeout=0.5)
            ser.write(b'*serial?\r\n')
            s = ser.read(size=64)
            serial_module = s.splitlines()[1]

            serial_module = str(serial_module).replace("'", "").replace("b", "")

            if "QTL" not in serial_module:
                serial_module = "QTL" + serial_module

            # Keep for debugging
            # module = str(i[0]), str(serial_module)

            if serial_module[7] == "-" and serial_module[10] == "-":
                serial_modules["SERIAL:" + str(i[0])] = serial_module
                logger.debug("Located quarch module: " + serial_module)

            ser.close()
            logger.debug("Finished scanning for Quarch devices on: " + str(i))
        except Exception as err:
            logger.debug("Exception during serial scan: " + str(err))
            pass
    return serial_modules


'''
Scan for all Quarch devices available over USB
'''


def list_USB(debuPrint=False, discovered_devices: Optional[List[DeviceInfo]] = None):
    from quarchpy.connection_specific.connection_USB import (
        QUARCH_BOOTLOADER_PRODUCT_IDS, QUARCH_PRODUCT_IDS)

    QUARCH_VENDOR_ID = 0x16d0

    usb1 = importUSB()

    context = usb1.USBContext()
    usb_list = context.getDeviceList()

    if debuPrint:
        printText(usb_list)

    usb_modules = dict()
    hdList = []
    # Connection target -> the USB product ID it answered on. A module in its
    # bootloader answers on a different one, which is both how it is
    # recognised and the only clue to which bootloader is running.
    usb_product_ids = dict()

    usb_permission_error = False

    for i in usb_list:
        i_handle = None
        if (i.device_descriptor.idVendor == QUARCH_VENDOR_ID
                and i.device_descriptor.idProduct in QUARCH_PRODUCT_IDS):
            try:
                logger.debug("Opening USB handle to quarch module: " + str(i))
                i_handle = i.open()
            except Exception as err:
                logger.debug("USB port open exception: " + str(err))
                if "LIBUSB_ERROR_ACCESS [-3]" in str(err):
                    logger.debug("Unable to communicate with Quarch module over USB, device may be in use already.")
                    if not platform == "win32":
                        if not os.path.isfile("/etc/udev/rules.d/20-quarchmodules.rules"):
                            usb_permission_error = True
                usb_modules["USB:???"] = "LOCKED MODULE"

            try:
                module_sn = i_handle.getASCIIStringDescriptor(3)
                if "1944" in module_sn or "2098" in module_sn:  #use enclosure number instead of serial number
                    hdList.append(i)
            except Exception as err:
                logger.debug("USB exception on reading serial number: " + str(err))
                usb_modules["USB:???"] = "LOCKED MODULE"
                continue

            try:
                if debuPrint:
                    printText(i_handle.getASCIIStringDescriptor(3) + " " + i_handle.getASCIIStringDescriptor(2) + " " + i_handle.getASCIIStringDescriptor(1))
            except Exception as err:
                logger.error("USB exception on reading descriptor strings: " + str(err))
                usb_modules["USB:???"] = "LOCKED MODULE"
                continue

            if "QTL" not in module_sn:
                module_sn = "QTL" + module_sn.strip()
            else:
                module_sn = module_sn.strip()

            if debuPrint:
                printText(module_sn)

            usb_modules["USB:" + module_sn] = module_sn
            usb_product_ids["USB:" + module_sn] = i.device_descriptor.idProduct
            if i.device_descriptor.idProduct in QUARCH_BOOTLOADER_PRODUCT_IDS:
                logger.debug("Located USB module in bootloader mode: "
                             + module_sn)
            else:
                logger.debug("Located USB module: " + module_sn)

            try:
                logger.debug("Closing USB handle to quarch module: " + str(i))
                i_handle.close()
            except Exception as err:
                logger.error("Exception on closing USB port: " + str(err))
                continue

    # Before returning the list of usb modules scan through the list for a 1944 create a quarch device and use sendCommand("*enclosure?")
    for module in hdList:
        quarchUSBDevice = module
        QquarchDevice = TQuarchUSB_IF(context)
        QquarchDevice.connection = quarchUSBDevice
        QquarchDevice.OpenPort()
        time.sleep(0.02)  # sleep sometimes needed before sending comand directly after opening device
        QquarchDevice.SetTimeout(2000)
        serialNo = (QquarchDevice.RunCommand("*serial?")).replace("\r\n", "")
        enclNo = (QquarchDevice.RunCommand("*enclosure?")).replace("\r\n", "")
        if 'Not Set' in enclNo:
            enclNo = serialNo

        keyToFind = "USB:QTL" + serialNo

        if keyToFind in usb_modules:
            del usb_modules[keyToFind]
            usb_modules["USB:QTL" + enclNo] = "QTL" + enclNo
            logger.debug("Located USB module: QTL" + enclNo)

        QquarchDevice.ClosePort()
        QquarchDevice.deviceHandle = None

    if usb_permission_error:
        logger.warning("Potential permission error accessing Quarch module(s) via USB.")
        logger.warning("If unknown, run the command 'sudo python3 -m quarchpy.run debug --fixusb' to add a new usb rule.")

    # Ensure discovered usb devices are populated if required.
    # Devices connected via USB must be enquired via *IDN?
    if discovered_devices is not None:
        # Each module is handled on its own. Previously one try/except covered
        # the whole loop, so a single module that failed to answer discarded
        # the details for every other module as well, and the caller was handed
        # an empty list with no indication that anything had gone wrong.
        for connection_target, userLevelSerial in usb_modules.items():
            # Skip anything already held by another program.
            if connection_target == "USB:???":
                continue

            discovered_device = DeviceInfo()
            discovered_device.connection_target = connection_target

            # The dictionary value is the number printed on the box: the loop
            # above has already swapped in the enclosure number for the module
            # types that need it. Keeping it means a caller never has to work
            # out which of the two serial numbers a customer would recognise.
            discovered_device.user_level_serial_number = userLevelSerial
            discovered_device.usb_product_id = usb_product_ids.get(
                connection_target)

            # A module in its bootloader is reported rather than questioned.
            # It answers no terminal command, so asking costs a timeout per
            # module and returns nothing; and dropping it would hide the one
            # module the user most needs to see, since it is the one that
            # cannot be used until it is brought back out. It has no
            # description of its own either, so it is given one.
            if discovered_device.usb_product_id in QUARCH_BOOTLOADER_PRODUCT_IDS:
                discovered_device.bootloader_mode = True
                discovered_device.serial_number = userLevelSerial
                discovered_device.name = "[BOOTLOAD]"
                discovered_devices.append(discovered_device)
                continue

            quarch_device = None
            parsed = False
            try:
                quarch_device = quarchDevice(connection_target)
                response = quarch_device.send_command("*IDN?")
                parsed = discovered_device.parse_idn_response(response)

                # The fixture's FPGA version is not in *IDN?, only its name.
                # Ask for it on the connection we already have, and only when
                # the module said there is a fixture: an empty bay answers
                # "FAIL: 0x66 -Fixture is not present or not responding".
                # Its own try, so a fixture that will not answer costs the
                # fixture columns and not the whole module.
                if parsed and discovered_device.has_fixture:
                    try:
                        discovered_device.parse_fixture_idn_response(
                            quarch_device.send_command("fix idn?"))
                    except Exception as e:
                        logger.debug("No fix idn? from %s: %s",
                                     connection_target, e)
            except Exception as e:
                logger.debug("No *IDN? from %s: %s", connection_target, e)
                continue
            finally:
                if quarch_device is not None:
                    try:
                        quarch_device.close_connection()
                    except Exception as e:
                        logger.debug("Could not close %s: %s",
                                     connection_target, e)

            if not parsed:
                logger.debug("Unusable *IDN? from %s: %r",
                             connection_target, response)
                continue

            # Not every module reports a Serial# line. Fall back to what the
            # scan is keyed on rather than leaving the field empty, accepting
            # that for a module inside an enclosure this is the enclosure's
            # number. The user-level serial above is unaffected either way.
            if not discovered_device.serial_number:
                discovered_device.serial_number = userLevelSerial

            discovered_devices.append(discovered_device)

    return usb_modules


'''
List all Quarch devices found over LAN, using a UDP broadcast scan
'''


def list_network(target_conn="all", debugPrint=False, lanTimeout=1, ipAddressLookup=None, discovered_devices: Optional[List[DeviceInfo]] = None):
    retVal = {}
    lan_modules = dict()
    specifiedDevice = None
    moduleFound = None
    mySocket = None
    ip_module = None
    module_name = None
    # Broadcast the message.
    logger.debug("Broadcast LAN discovery message for UDP scan to all network interfaces")
    ipList = socket.gethostbyname_ex(socket.gethostname())
    ipList[2].append("")
    logger.debug(os.path.basename(__file__) + ": Discovered the following interfaces: " + str(ipList))

    for ip in ipList[2]:
        logger.debug(os.path.basename(__file__) + ": Broadcasting on : " + ip)
        try:
            mySocket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            mySocket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            mySocket.settimeout(lanTimeout)
            mySocket.bind((ip, 56732))
        except Exception as err:
            logger.debug("Error while trying to bind to network interfaces: " + " Error: " + str(err))

        if ipAddressLookup is not None:
            # Attempts to find the device through UDP then REST
            specifiedDevice, moduleFound = lookupDevice(str(ipAddressLookup).strip(), mySocket, lan_modules, moduleFound)

        mySocket.sendto(b'Discovery: Who is out there?\0\n', ('255.255.255.255', 30303))
        counter = 0
        # Receive messages until timeout.
        while True:
            network_modules = {}
            msg_received = None
            counter += 1

            try:
                # recvfrom returns a tuple: (bytes_data, (address, port))
                msg_received = mySocket.recvfrom(1024)
            except Exception as e:
                logger.debug(str(e))
                if specifiedDevice is not None:
                    msg_received = specifiedDevice
                    specifiedDevice = None
                else:
                    break

            # --- ROBUST DATA EXTRACTION ---
            # If msg_received is a tuple (data, addr), split them out
            if isinstance(msg_received, tuple) and len(msg_received) >= 2:
                raw_payload = msg_received[0]
                addr_info = msg_received[1]  # This is (ip, port)
            else:
                # Fallback if data is raw bytes or something else
                raw_payload = msg_received
                addr_info = ("0.0.0.0", 0)

            # Ensure we have bytes to split
            if isinstance(raw_payload, bytes):
                splits = raw_payload.split(b"\r\n")
            else:
                continue  # Skip this iteration if we don't have valid data

            # Remove empty trailing element if it exists
            if splits and splits[-1] == b"":
                del splits[-1]
            # ------------------------------

            # Decode and extend discovered_devices
            network_discovered_device = None
            if discovered_devices is not None:
                discovered_device = DeviceInfo()
                discovered_device.populate_from_packet(
                    decode_locate_packet(splits))
                discovered_devices.append(discovered_device)
                # Its connection target is filled in further down, once the
                # protocols this module actually answers on are known.
                network_discovered_device = discovered_device

            cont = 0
            for lines in splits:
                if cont <= 1:
                    index = cont
                    data = repr(lines).replace("'", "").replace("b", "")
                    cont += 1
                else:
                    # lines[0] returns an int, so we use slicing lines[0:1] to keep it bytes
                    index = repr(lines[0:1]).replace("'", "").replace("b", "")
                    data = repr(lines[1:]).replace("'", "").replace("b", "")
                network_modules[index] = data

            module_name = get_user_level_serial_number(network_modules)
            logger.debug("Found UDP response: " + str(module_name))

            # FIXED: Safely get the IP from our extracted addr_info
            ip_module = addr_info[0].strip() if isinstance(addr_info, (tuple, list)) else "Unknown"
            try:
                # Add a QTL before modules without it.
                if "QTL" not in module_name.decode("utf-8"):
                    module_name = "QTL" + module_name.decode("utf-8")
            except:
                # Add a QTL before modules without it.
                if "QTL" not in module_name:
                    module_name = "QTL" + module_name

            # Helper to check if this module already exists in our list with a proper IP
            def is_duplicate_ghost(name, current_modules, protocol):
                if ip_module != "0.0.0.0":
                    return False
                # Check if any existing entry for this protocol has the same module name
                return any(m_name == name for key, m_name in current_modules.items() if key.startswith(protocol))

            # Ensure module_name is a string for dictionary values and logging
            if isinstance(module_name, bytes):
                module_name = module_name.decode("utf-8", errors="ignore")

            # Checks if there's a value in the TELNET key.
            if target_conn.lower() in ["all", "telnet"]:
                if network_modules.get("\\x8a") or network_modules.get("138"):
                    if not is_duplicate_ghost(module_name, lan_modules, "TELNET:"):
                        lan_modules[f"TELNET:{ip_module}"] = module_name
                        logger.debug(f"Found Telnet module: {module_name} at {ip_module}")

            # Checks if there's a value in the REST key.
            if target_conn.lower() in ["all", "rest"]:
                if network_modules.get("\\x84") or network_modules.get("132"):
                    if not is_duplicate_ghost(module_name, lan_modules, "REST:"):
                        lan_modules[f"REST:{ip_module}"] = module_name
                        logger.debug(f"Found REST module: {module_name} at {ip_module}")

            # Checks if there's a value in the TCP key.
            if target_conn.lower() in ["all", "tcp"]:
                if network_modules.get("\\x85") or network_modules.get("133"):
                    if not is_duplicate_ghost(module_name, lan_modules, "TCP:"):
                        lan_modules[f"TCP:{ip_module}"] = module_name
                        logger.debug(f"Found TCP module: {module_name} at {ip_module}")

            # Record how to reach this module. A networked module may answer
            # on several protocols; prefer them in the same order scanDevices
            # uses when it picks a favourite connection.
            if network_discovered_device is not None:
                # get_user_level_serial_number() produced this from the same
                # packet, so it matches the scan dictionary exactly.
                network_discovered_device.user_level_serial_number = module_name

            if network_discovered_device is not None and ip_module != "0.0.0.0":
                for protocol in ("TCP", "REST", "TELNET"):
                    if f"{protocol}:{ip_module}" in lan_modules:
                        network_discovered_device.connection_target = \
                            f"{protocol}:{ip_module}"
                        break
        mySocket.close()
    if ipAddressLookup is not None:
        if moduleFound is None:
            printText("IP Scan failed, no module found.")
        else:
            printText("IP Scan succeeded, module found: " + str(moduleFound))
    logger.debug("Finished UDP scan")
    retVal.update(lan_modules)
    return retVal


def get_user_level_serial_number(network_modules):
    """

    :param network_modules:
    :return:
    """
    list_of_multi_module_units = ["1995"]  # List of modules that require enclosure number + Port to be displayed.
    module_name = None

    # Filter the raw message to get the module and ip address.
    if "134" in network_modules.keys():
        module_name = network_modules.get("134").strip()  # enclosure number only
        for module in list_of_multi_module_units:
            if module in module_name:
                module_name += "-" + network_modules.get("135").strip()  # enclosure number with port
                break
    elif "\\x86" in network_modules.keys():
        module_name = network_modules.get("\\x86").strip()  # enclosure number only
        if "\\xff" in module_name:
            if "131" in network_modules.keys():
                module_name = module_name = network_modules.get("131").strip()  # serial number
            elif "\\x83" in network_modules.keys():
                module_name = module_name = network_modules.get("\\x83").strip()  # serial number
        for module in list_of_multi_module_units:
            if module in module_name:
                module_name += "-" + network_modules.get("\\x87").strip()  # enclosure number with port
                break
    else:
        if "131" in network_modules.keys():
            module_name = module_name = network_modules.get("131").strip()  # serial number
        elif "\\x83" in network_modules.keys():
            module_name = module_name = network_modules.get("\\x83").strip()  # serial number

    return module_name


''''''


def lookupDevice(ipAddressLookup, mySocket, lan_modules, module_found):
    specifiedDevice = None
    try:
        # For future reference, 0 is the C terminator for a string
        timeout = mySocket.gettimeout()
        logger.debug("Ipaddress lookup =" + ipAddressLookup + "  timeout = " + str(timeout))

        mySocket.sendto(b'Discovery: Who is out there?\0\n', (str(ipAddressLookup).strip(), 30303))
        specifiedDevice = mySocket.recvfrom(256)
        # Check to see if the response contains the connection protocol
        return specifiedDevice
    except Exception as e:
        logger.debug("Error during UDP lookup of IP address " + str(ipAddressLookup) + "  Error: " + str(e))
        logger.debug("No Quarch module found at this address. Please check the IP address and that you can ping it.\r\n")

    if specifiedDevice is None:  #Only True if TCP not found or errored
        try:
            restCon = connection_ReST.ReSTConn(str(ipAddressLookup).replace("\r\n", ""))
            restDevice = restCon.sendCommand("*enclosure?")  #Try use enclosure for PPMs
            if "fail" in restDevice.lower():  # This will fail nicely for other modules
                restDevice = restCon.sendCommand("*serial?")  # and serial number will be used in place.
            if not str(restDevice).startswith("QTL"):
                restDevice = "QTL" + restDevice
            # Exit as device was found correctly
            # Add the item to list
            lan_modules["REST:" + str(ipAddressLookup).replace("\r\n", "")] = restDevice
            module_found = restDevice
            specifiedDevice = None  # Don't return rest connection, to bypass tcp parsing.
        except Exception as e:
            logger.debug("Error During REST scan of IP address " + str(ipAddressLookup) + "  Error: " + str(e))
            logger.debug("Please check the IP address and that you can ping it.\r\n")
        try:
            # Keep for debugging purposes
            # from threading import Thread
            # t = Thread(target=connection_TCP.TCPConn, args=(str(ipAddressLookup).replace("\r\n", ""),))
            # t.daemon = True
            # t.start()
            # t.join(50)
            # if t.is_alive():
            #     raise TimeoutError("Timeout during TCP Connection attempt.")

            tcpCon = connection_TCP.TCPConn(str(ipAddressLookup).replace("\r\n", ""))
            tcpDevice = tcpCon.sendCommand("*enclosure?")  #Try use enclosure for PPMs
            if "fail" in tcpDevice.lower():  # This will fail nicely for other modules
                tcpDevice = tcpCon.sendCommand("*serial?")  # and serial number will be used in place.
            if not str(tcpDevice).startswith("QTL"):
                tcpDevice = "QTL" + tcpDevice
            # Exit as device was found correctly
            # Add the item to list
            lan_modules["TCP:" + str(ipAddressLookup).replace("\r\n", "")] = tcpDevice
            module_found = tcpDevice
            specifiedDevice = None  # Don't return tcp connection, to bypass tcp parsing.
        except Exception as e:
            logger.debug("Error During TCP scan of IP address " + str(ipAddressLookup) + "  Error: " + str(e))
            logger.debug("Please check the IP address and that you can ping it.\r\n")

        # Needs to return None so previous method will not attempt another lookup.
        return specifiedDevice, module_found
    return None


def getSerialNumberFromConnectionTarget(connectionTarget):
    """
                        Takes in the connection target and returns the serial number of a module found on the standard scan.

                        Parameters
                        ----------
                        connectionTarget= : str
                            The connection target of the module you would like to know the serial number of.

                        Returns
                        -------
                        ret_val : str
                            The Serial number of the supplied device.

    """
    myDict = scanDevices(favouriteOnly=False)
    for k, v in myDict.items():
        if k == connectionTarget:
            return v
    return None


def get_connection_target(module_string, scan_dictionary=None, connection_preference=None, include_conn_type=True):
    """
                        Takes in the connection type and serial number of a module and returns the connection target.

                        Parameters
                        ----------
                        module_string= : str
                            The connection type and serial number combination eg. TCP:QTL1999-05-005.

                        scan_dictionary= :dict, optional
                            A scan dictionary can be passed so that a scan does not need to take place on every call.
                            This would be advised if calling this for every item in a list of serial numbers.

                        connection_preference= : list str, optional
                            The preference of which connection type to prioratise if none it given.
                            Defaults to "USB", "TCP", "SERIAL", "REST", "TELNET" in that order.

                        include_conn_type = : boolean, optional
                            Decided whether the connection type will appear in the return value eg. TCP:192.168.1.1 vs 192.168.1.1

                        Returns
                        -------
                        ret_val : str
                            The Connection target of the supplied device.
    """
    logger.debug("Getting connection target for : " + str(module_string))
    if connection_preference is None:
        connection_preference = ["USB", "TCP", "SERIAL", "REST", "TELNET"]
    module_string.replace("::", ":")  #QIS/QPS format to QuarchPy format
    delimeter_pos = module_string.find(":")
    if delimeter_pos == -1:
        con_type = None
        serial_number = module_string.lower()
    else:
        con_type = module_string[:delimeter_pos]
        serial_number = module_string[delimeter_pos + 1:].lower()
    if serial_number.find("qtl") != -1:
        serial_number = serial_number.replace("qtl", "")
    if scan_dictionary is None:
        logger.debug("Scanning for devices...")
        scan_dictionary = scanDevices(favouriteOnly=False, filterStr=[serial_number])

    ret_val = "Fail Module Not Found"

    if con_type is None:
        connection_found = False
        for con_type in connection_preference:
            if not connection_found:
                for k, v in scan_dictionary.items():
                    if k.__contains__(con_type):
                        ret_val = k
                        connection_found = True
    else:
        for k, v in scan_dictionary.items():
            if k.lower().__contains__(con_type.lower()):
                ret_val = k

    if not include_conn_type and not ret_val.__contains__("Fail"):
        delimeter_pos = ret_val.find(":")
        ret_val = ret_val[delimeter_pos + 1:]

    return ret_val


'''
Scans for Quarch modules across the given interface(s). Returns a dictionary of module addresses and serial numbers
'''


def filter_module_type(module_type_filter, found_devices):
    """
    Used in scandevices to filter modules by their type.
    Uses config files.

    :param module_type_filter: Acceptable values are 'Cable', 'Card', 'Drive', 'Power', 'Switch'
    :param found_devices: List of found devices passed from scan_devices
    :return: Returns all devices in found devices that are of 'module filter type'
    """
    accepted_qtl_numbers = return_module_type_list(module_type_filter)
    accepted_qtl_numbers = [x.lower() for x in accepted_qtl_numbers]
    filtered_devices = {}
    if not accepted_qtl_numbers:
        return {}
    for key, value in found_devices.items():
        if "qtl" in str(value).lower():
            qtl_num = str(value[str(value.lower()).index("qtl"):str(value).index("-")]).lower()
            if any(qtl_num in x for x in accepted_qtl_numbers):
                filtered_devices.update({key: value})
    return filtered_devices


def scan_mDNS(mdnsListener, zeroconf=None):
    from zeroconf import ServiceBrowser, Zeroconf
    if zeroconf is None:
        zeroconf = Zeroconf()
    listener = mdnsListener
    browser = ServiceBrowser(zeroconf, "_http._tcp.local.", listener)
    return browser


'''
Scans for Quarch modules across the given interface(s). Returns a dictionary of module addresses and serial numbers
'''


def scanDevices(target_conn="all", lanTimeout=1, scanInArray=True, favouriteOnly=True, filterStr=None, module_type_filter=None, ipAddressLookup=None, discovered_devices=None):
    foundDevices = dict()
    scannedArrays = list()

    # Setup mdns with zeroconf
    # Ensure listener/zeroconf instance stay persistent (ensures only one thread is used for each scan cycle)
    mdns_listener = MyListener().get_instance()
    zeroconf = mdns_listener.get_zeroconf()
    # Setup new mdns discovery service for every scan cycle
    browser = scan_mDNS(mdns_listener, zeroconf)
    # Set target_conn
    mdns_listener.target_conn = target_conn.lower()

    if target_conn.lower() == "all":
        foundDevices = list_USB(discovered_devices=discovered_devices)
        foundDevices = mergeDict(foundDevices, list_serial())
        try:
            # This will fail if the test machine is not connected to a network
            foundDevices = mergeDict(foundDevices, list_network("all", ipAddressLookup=ipAddressLookup, lanTimeout=lanTimeout, discovered_devices=discovered_devices))
            foundDevices = mergeDict(foundDevices, mdns_listener.get_found_devices())
        except Exception as e:
            logger.error(e)
            logger.warning("Network scan failed, check network connection")

    if target_conn.lower() == "serial":
        foundDevices = list_serial()

    if target_conn.lower() == "usb":
        foundDevices = list_USB(discovered_devices=discovered_devices)

    if target_conn.lower() == "tcp" or target_conn.lower() == "rest" or target_conn.lower() == "telnet":
        foundDevices = list_network(target_conn, ipAddressLookup=ipAddressLookup, lanTimeout=lanTimeout, discovered_devices=discovered_devices)
        foundDevices = mergeDict(foundDevices, mdns_listener.get_found_devices())

    if scanInArray:
        for k, v in foundDevices.items():  # k=Connection target, v=serial number
            if k not in scannedArrays:
                scannedArrays.append(k)
                if isThisAnArrayController(v):
                    try:
                        myQuarchDevice = quarchDevice(k)
                        myArrayController = quarchArray(myQuarchDevice)
                        scannedDevices = myArrayController.scanSubModules()
                        foundDevices = mergeDict(foundDevices, scannedDevices)
                        myArrayController.close_connection()
                    except Exception as e:
                        logger.debug(e, exc_info=True)
                        logger.debug("Cannot get serial number. Quarch device may be in use by another program.")
                        foundDevices[k] = "DEVICE IN USE"

    if favouriteOnly:

        # Sort list in order of connection type preference. Can be changed by changing position in conPref list. This must be done so that it is in the correct format for picking the favourite connections.
        index = 0
        sortedFoundDevices = {}
        conPref = ["USB", "TCP", "SERIAL", "REST", "TELNET"]
        while len(sortedFoundDevices) != len(foundDevices):
            for k, v in foundDevices.items():
                if conPref[index] in k:
                    sortedFoundDevices[k] = v
            index += 1

        # new dictionary only containing one favourite connection to each device.
        favConFoundDevices = {}
        index = 0
        for k, v in sortedFoundDevices.items():
            if favConFoundDevices == {} or not v in favConFoundDevices.values():
                favConFoundDevices[k] = v
        foundDevices = favConFoundDevices

    # Sort by alphabetic order of key
    sortedFoundDevices = sorted(foundDevices.items(), key=operator.itemgetter(1))
    foundDevices = dict(sortedFoundDevices)
    if filterStr is not None:
        filteredDevices = {}
        for k, v in foundDevices.items():
            for j in filterStr:
                if (
                        j in v or "LOCKED MODULE" in v):  #show locked modules too incase the module you are looking for is on the system but is locked
                    filteredDevices[k] = v
        foundDevices = filteredDevices

    # used to filter module via type ( Power / Drive / ...)
    if module_type_filter:
        foundDevices = filter_module_type(module_type_filter, foundDevices)
    # Cancels the mdns discovery service (required to close active thread)
    browser.cancel()

    # The filters above apply to foundDevices only. Filter out the extra
    if discovered_devices is not None:
        _reconcileDiscoveredDevices(discovered_devices, foundDevices)

    return foundDevices


def _reconcileDiscoveredDevices(discovered_devices, foundDevices):
    '''
    Rebuilds the collected device records in place so that there is exactly one
    for every entry the scan returned, in the same order.

    The filters above are applied to foundDevices only, so without this the
    detail list could hold modules that a filter had removed, and could hold
    the same module more than once when it answered on several protocols.

    Records are matched to the entries by user-level serial number rather than
    by connection target, because favouriteOnly picks one protocol per module
    and that is not necessarily the one the record was built from. The entry's
    key is then written back as the record's connection_target, so the target
    it carries is always one the caller can open.

    The user-level serial is what the scan dictionary is keyed on: for a module
    inside an enclosure that is the enclosure's number, not the component's, so
    matching on serial_number would find nothing for exactly those modules.
    Every scan path sets it, so a record without one has a scan path behind it
    that forgot to, and dropping that record is how it gets noticed.

    A module can be returned under more protocols than there are records to go
    round: the network scan builds one record per module from its announce
    packet, however many protocols that module then answers on. With
    favouriteOnly off, such a module is copied so that each of its connections
    is listed, which is the point of turning favouriteOnly off.
    '''
    bySerial = {}
    byTarget = {}
    for device in discovered_devices:
        serial = _normalisedSerial(
            getattr(device, "user_level_serial_number", None))
        if serial:
            bySerial.setdefault(serial, []).append(device)
        target = getattr(device, "connection_target", None)
        if target is not None:
            byTarget.setdefault(target, device)

    def candidatesFor(serialNumber):
        return bySerial.get(_normalisedSerial(serialNumber), [])

    claimed = {}
    used = set()

    # First claim: the record built from this very connection. A USB record
    # was read from the module itself with *IDN?, so it is worth more than a
    # broadcast packet and should not be displaced by one.
    for target, serialNumber in foundDevices.items():
        device = byTarget.get(target)
        if (device is not None and id(device) not in used
                and device in candidatesFor(serialNumber)):
            used.add(id(device))
            claimed[target] = device

    # Then any record not yet spoken for.
    for target, serialNumber in foundDevices.items():
        if target in claimed:
            continue
        device = next((c for c in candidatesFor(serialNumber)
                       if id(c) not in used), None)
        if device is not None:
            used.add(id(device))
            claimed[target] = device

    # Finally, copy for the connections left over. Prefer a record from the
    # same address, so a TCP entry is described by the module's own network
    # record rather than by what it said over USB.
    for target, serialNumber in foundDevices.items():
        if target in claimed:
            continue
        candidates = candidatesFor(serialNumber)
        if not candidates:
            # Nothing was collected for this entry: a module held by another
            # program, or one that did not answer *IDN?.
            continue
        sameAddress = [c for c in candidates
                       if _connectionAddress(c.connection_target)
                       == _connectionAddress(target)]
        claimed[target] = copy.deepcopy((sameAddress or candidates)[0])

    kept = []
    for target in foundDevices:
        device = claimed.get(target)
        if device is None:
            continue
        device.connection_target = target
        kept.append(device)

    discovered_devices[:] = kept


def _connectionAddress(connectionTarget):
    '''
    The part of a connection target that identifies the module rather than the
    protocol: "TCP:10.0.9.154" and "REST:10.0.9.154" are the same module.
    '''
    if not connectionTarget:
        return None
    return str(connectionTarget).partition(":")[2].strip().upper() or None


def _normalisedSerial(serialNumber):
    '''
    Serial numbers for comparison only. Returns None for the placeholder
    values the scan uses when a module could not be read.
    '''
    if not serialNumber:
        return None
    text = str(serialNumber).strip().upper()
    if not text or text in ("LOCKED MODULE", "DEVICE IN USE", "???"):
        return None
    return text


'''
Prints out a list of Quarch devices nicely onto the terminal, numbering each unit
'''


def listDevices(scanDictionary):
    if not scanDictionary:
        printText("No quarch devices found to display")
    else:
        x = 1
        for k, v in scanDictionary.items():
            printText('{0:>3}'.format(str(x)) + " - " + '{0:<18}'.format(
                v) + "\t" + k)  # add padding to keep responses in line
            x += 1





def scanDevicesWithDetails(target_conn="all", lanTimeout=1, scanInArray=False,
                           favouriteOnly=True, filterStr=None,
                           module_type_filter=None, ipAddressLookup=None):
    '''
    Scans for Quarch modules and returns what each one reports about itself.

    Unlike scanDevices(), which returns a {connection target: serial} dictionary,
    this returns DeviceInfo objects carrying the module's firmware, FPGA,
    fixture and network details, along with the connection target needed to open
    a connection to it.

    Reading the details of a USB module requires briefly connecting to it and
    sending *IDN?. Network modules are decoded from their announce packet and cost
    nothing extra.
    '''

    discovered_devices: List[DeviceInfo] = []
    scanDevices(target_conn=target_conn, lanTimeout=lanTimeout,
                scanInArray=scanInArray, favouriteOnly=favouriteOnly,
                filterStr=filterStr, module_type_filter=module_type_filter,
                ipAddressLookup=ipAddressLookup,
                discovered_devices=discovered_devices)
    return discovered_devices


def _detailValue(rawValue):
    '''
    Returns the version half of a "part number,version" field, or "-" when the
    module did not report one. Modules report these as a single string, for
    example "QTL2267-01,5.000".
    '''
    if rawValue is None:
        return "-"
    text = str(rawValue).strip()
    if text == "" or text.lower() in ("not set", "qtl0000", "qtlffff"):
        return "-"
    return text.partition(",")[2].strip() or text


def _deviceName(discoveredDevice):
    '''
    Returns the identifier the customer would recognise.

    That is the user-level serial number: the one printed on the box. For a
    module inside an enclosure it is the enclosure's number rather than the
    component's, and for a unit holding several modules it carries the port as
    well, so a QTL1995 is listed once per port.

    Not every module supplies every field, so this falls back through the
    alternatives rather than returning nothing.
    '''
    for attribute in ("user_level_serial_number", "serial_number",
                      "enclosure_serial_number", "part_number", "name"):
        value = getattr(discoveredDevice, attribute, None)
        if value and str(value).strip().lower() != "not set":
            return str(value).strip()
    return discoveredDevice.connection_target or "Unknown"


def _partNumber(rawValue):
    '''
    Returns the part number half of a "part number,version" field, or "-" when
    the module did not report one. This is what identifies which update file a
    component needs, so it is shown alongside the version rather than dropped.
    '''
    if rawValue is None:
        return "-"
    text = str(rawValue).strip()
    if text == "" or text.lower() in ("not set", "qtl0000", "qtlffff"):
        return "-"
    partNumber = text.partition(",")[0].strip()
    return partNumber if "," in text else "-"


def _deviceRow(discoveredDevice):
    '''
    Returns the desired device info for device selection.
    '''
    idn = discoveredDevice.idn_info
    fixture = discoveredDevice.fixture_idn_info

    fpgas = []
    if idn is not None:
        for attribute in ("fpga_1", "fpga_2", "fpga_3", "fpga_4"):
            value = getattr(idn, attribute, None)
            if value:
                fpgas.append(value)

    fpgaText = _detailValue(fpgas[0]) if fpgas else "-"
    if len(fpgas) > 1:
        fpgaText += " (+{0})".format(len(fpgas) - 1)

    return [
        _deviceName(discoveredDevice),
        str(getattr(idn, "name", "") or "")[:34],
        _detailValue(getattr(idn, "firmware", None)),
        fpgaText,
        _fixtureName(discoveredDevice),
        _partNumber(getattr(fixture, "fixture_fpga", None)),
        _detailValue(getattr(fixture, "fixture_fpga", None)),
        discoveredDevice.connection_target or "-",
    ]


def _fixtureName(discoveredDevice):
    '''
    Returns the fixture's own identifier, where the module reported one. This
    is the fixture itself rather than the FPGA fitted to it.
    '''
    fixture = discoveredDevice.fixture_idn_info
    name = getattr(fixture, "fixture_name", None)
    # is_set rather than a list of its own: an empty bay reports "Not Found"
    # over USB, and a second copy of UNSET_VALUES would not know that.
    return str(name).strip() if is_set(name) else "-"





'''
Prints a numbered table of modules and what each one reports about itself.

Separate from userSelectDeviceWithDetails so that a caller which already has
a device list, or which does not want to prompt, can still show the same
table.
'''


def displayDeviceTable(discovered_devices, message=""):
    displayTable([_deviceRow(device) for device in discovered_devices],
                 tableHeaders=["Module", "Description", "FW", "FPGA",
                               "Fixture", "Fixture FPGA", "Fix Ver",
                               "Connection"],
                 indexReq=True, message=message)


def userSelectDeviceWithDetails(message=None, title=None, target_conn="all",
                                lanTimeout=1, favouriteOnly=True,
                                filterStr=None, discovered_devices=None):
    '''
    Scans for modules, shows what each one reports, and asks the user to choose.

    Accepts a single index ("3"), a list ("1,2,5") or a range ("1-3"), and any
    mixture of those. Returns the DeviceInfo objects selected, each carrying
    the connection_target needed to open it:

        for device in userSelectDeviceWithDetails():
            myQuarchDevice = getQuarchDevice(device.connection_target)

    Returns an empty list if nothing was found or nothing was chosen.
    '''
    if title is None:
        title = "Select a Device"
    if message is None:
        message = "Select one or more modules. Use 1 or 1,3 or 1-3."

    if discovered_devices is None:
        printText("Scanning for devices...")
        discovered_devices = scanDevicesWithDetails(
            target_conn=target_conn, lanTimeout=lanTimeout,
            favouriteOnly=favouriteOnly, filterStr=filterStr)

    if not discovered_devices:
        printText("No Quarch modules found.")
        return []

    displayDeviceTable(discovered_devices, message=title)

    answer = requestDialog(title=title, message=message)
    if answer is None or str(answer).strip() == "":
        return []

    wanted = userRangeIntSelection(str(answer), intLength=None)
    if not wanted:
        printText("'{0}' is not a selection. Use 1 or 1,3 or 1-3.".format(
            str(answer).strip()))
        return []

    selected = []
    for item in wanted:
        try:
            index = int(item)
        except (TypeError, ValueError):
            printText("Ignoring '{0}': not a number.".format(item))
            continue
        if 1 <= index <= len(discovered_devices):
            device = discovered_devices[index - 1]
            if device not in selected:
                selected.append(device)
        else:
            printText("Ignoring '{0}': there are {1} modules.".format(
                index, len(discovered_devices)))

    return selected


def _componentCell(component):
    """One component as a table cell: what it runs, and what is published.

    An update shows both versions, so the user sees what they would be
    moving to without opening anything. A module ahead of the published
    version shows that version in brackets: a smaller number than the one
    they are running, which explains the "?" on its own.
    """
    symbol = status_symbol(component.status)
    if component.status == UPDATE_AVAILABLE:
        return "{0} {1} {2}".format(component.currentV, symbol,
                                    component.latestV)
    if component.status == UNKNOWN and component.latestV:
        # Ahead of what is published. Showing that version explains the
        # "?": it is smaller than the one they are running.
        return "{0} {1}({2})".format(component.currentV, symbol,
                                     component.latestV)
    # Up to date, or nothing published. Repeating a version that matches
    # would only add noise to the column.
    return "{0} {1}".format(component.currentV, symbol)


def _checkRow(discoveredDevice, components):
    byRole = {component.role: component for component in components}

    # Every FPGA, not just the first. Collapsing them into one cell with a
    # "(+1)" would hide an available update on the second, which is the one
    # thing this table exists to show.
    fpgas = [_componentCell(byRole[role])
             for role in ("fpga_1", "fpga_2", "fpga_3", "fpga_4")
             if role in byRole]

    description = str(getattr(discoveredDevice, "name", "") or "")
    description = description if len(description) <= 50 else description[:47] + "..."

    retVal=[
        _deviceName(discoveredDevice),
        description,
        _componentCell(byRole["firmware"]) if "firmware" in byRole else "-",
        "; ".join(fpgas) if fpgas else "-",
        _fixtureName(discoveredDevice),
        (_componentCell(byRole["fixture_fpga"])
         if "fixture_fpga" in byRole else "-"),
        discoveredDevice.connection_target or "-",
    ]
    return retVal


def displayDeviceFWTable(discovered_devices=None, catalogue=None, message=""):
    """Prints the modules with each component checked against what is published.

    Args:
        discovered_devices: the DeviceInfo records to show. Omit it to scan
            first. Pass the records from an earlier scan to show them
            without scanning again, which over USB costs a connection to
            every module.
        catalogue: the published list. Fetched, and refreshed where that is
            possible, if not given.
        message: a heading for the table.

    Returns:
        The catalogue used, so a caller showing several tables does not
        fetch it again.
    """
    if discovered_devices is None:
        discovered_devices = scanDevicesWithDetails()

    # None means "not scanned yet"; an empty list means a scan found
    # nothing. Only the second is something to tell the user about.
    if not discovered_devices:
        printText("No Quarch modules to check.")
        return catalogue

    result = None
    if catalogue is None:
        catalogue, result = Catalogue.load_latest()

    displayTable([_checkRow(device, check_for_updates(device, catalogue))
                  for device in discovered_devices],
                 tableHeaders=["Module", "Description", "FW", "FPGA",
                               "Fixture", "Fixture FPGA", "Connection"],
                 indexReq=True, message=message)

    # Say what the answers are worth. "Up to date" means nothing unless the
    # list being compared against is known to be the current one.
    if catalogue.verified:
        printText("Checked against the published versions.")
    else:
        built = catalogue.generated or "an unknown date"
        printText("Could not check for a newer published list, so these are "
                  "accurate up to {0}.".format(built))
        if result is not None and result.message:
            logger.debug("manifest refresh: %s", result.message)

    return catalogue


def userSelectDeviceFWCheck(message=None, title=None, target_conn="all",
                            lanTimeout=1, favouriteOnly=True,
                            filterStr=None, discovered_devices=None,
                            catalogue=None):
    """Scans, shows what is out of date, and asks the user to choose.

    Takes the same arguments as userSelectDeviceWithDetails and returns the
    same DeviceInfo list, so a caller swaps one call for the other.
    """
    if title is None:
        title = "Select a Device"
    if message is None:
        message = "Select one or more modules. Use 1 or 1,3 or 1-3."

    if discovered_devices is None:
        printText("Scanning for devices...")
        discovered_devices = scanDevicesWithDetails(
            target_conn=target_conn, lanTimeout=lanTimeout,
            favouriteOnly=favouriteOnly, filterStr=filterStr)

    if not discovered_devices:
        printText("No Quarch modules found.")
        return []

    displayDeviceFWTable(discovered_devices, catalogue=catalogue,
                         message=title)

    answer = requestDialog(title=title, message=message)
    if answer is None or str(answer).strip() == "":
        return []

    wanted = userRangeIntSelection(str(answer), intLength=None)
    if not wanted:
        printText("'{0}' is not a selection. Use 1 or 1,3 or 1-3.".format(
            str(answer).strip()))
        return []

    selected = []
    for item in wanted:
        try:
            index = int(item)
        except (TypeError, ValueError):
            printText("Ignoring '{0}': not a number.".format(item))
            continue
        if 1 <= index <= len(discovered_devices):
            device = discovered_devices[index - 1]
            if device not in selected:
                selected.append(device)
        else:
            printText("Ignoring '{0}': there are {1} modules.".format(
                index, len(discovered_devices)))

    return selected


'''
Requests the user to select one of the devices in the given list
'''


def userSelectDevice(scanDictionary=None, scanFilterStr=None, favouriteOnly=True, message=None, title=None, nice=False, additionalOptions=None, target_conn="all"):
    if User_interface.instance is not None and User_interface.instance.selectedInterface == "testcenter":
        nice = False
    if message is None:
        message = "Please select a quarch device"
    if title is None:
        title = "Select a Device"
    ip_address = None
    while True:
        # Scan first, if no list is supplied
        if scanDictionary is None:
            printText("Scanning for devices...")
            if ip_address is None:
                scanDictionary = scanDevices(filterStr=scanFilterStr, favouriteOnly=favouriteOnly, target_conn=target_conn)
            else:
                scanDictionary = scanDevices(filterStr=scanFilterStr, favouriteOnly=favouriteOnly, target_conn=target_conn, ipAddressLookup=ip_address)

        if len(scanDictionary) < 1:
            scanDictionary["***No Devices Found***"] = "***No Devices Found***"

        if nice:  # Prepare the data for niceListSelection using displayTable().
            if additionalOptions is None:
                additionalOptions = ["Specify IP Address", "Rescan", "Quit"]
            tempList = []
            for k, v in scanDictionary.items():
                tempEl = [v]
                charPos = k.find(":")
                tempEl.append(k)
                tempList.append(tempEl)
            adOp = []
            for option in additionalOptions:
                adOp.append([option] * 2)  # Put option in all columns
                #adOp.append([option,"-"])
            userStr = listSelection(title, message, tempList, additionalOptions=adOp, indexReq=True, nice=nice, tableHeaders=["Selection", "Description"])
            userStr = userStr[2]  #With the data formatted in this way the ConnTarget will always be in userStr[2]

        else:  # Prepare data for old style selection or testCenter
            devicesString = []
            for k, v in scanDictionary.items():
                charPos = k.find(":")
                devicesString.append(k + '=' + v + ": " + k[:charPos])
            devicesString = ','.join(devicesString)
            if additionalOptions is None:
                additionalOptions = "Specify IP Address=IP Scan,Rescan=Rescan,Quit=Quit"
            userStr = listSelection(title=title, message=message, selectionList=devicesString,
                                    additionalOptions=additionalOptions)

        # Process the user response
        if userStr.lower() in 'quit':
            return "quit"
        elif userStr.lower() in 'rescan':
            ip_address = None
            scanDictionary = None
            favouriteOnly = True
        elif userStr.lower() in 'all conn types':
            ip_address = None
            scanDictionary = None
            favouriteOnly = False
        elif userStr.lower() in 'specify ip address':
            ip_address = requestDialog("Please input IP Address of the module you would like to connect to: ")
            scanDictionary = None
            favouriteOnly = False
        else:
            # Return the address string of the selected module
            return userStr
