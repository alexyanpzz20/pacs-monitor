import logging
import traceback
import os
from pydicom import dcmread
from pydicom.errors import InvalidDicomError
from pynetdicom import AE, StoragePresentationContexts, debug_logger
from pynetdicom.sop_class import Verification
from pydicom.uid import ExplicitVRLittleEndian, ImplicitVRLittleEndian, ExplicitVRBigEndian

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("DicomSender")

# Add all presentation contexts
presentation_contexts = StoragePresentationContexts

def send_dicom_file(filepath, pacs_ae, pacs_ip, pacs_port, local_ae="USB_UPLOADER"):
    """
    Sends a single DICOM file to the specified PACS node.
    Returns (success: bool, message: str)
    """
    try:
        ds = dcmread(filepath)
        
        ae = AE(ae_title=local_ae)
        ae.requested_contexts = presentation_contexts

        assoc = ae.associate(pacs_ip, int(pacs_port), ae_title=pacs_ae)
        
        if assoc.is_established:
            status = assoc.send_c_store(ds)
            assoc.release()
            
            if status:
                code = status.Status
                if code == 0x0000:
                    return True, "Success"
                elif code in [0xB000, 0xB006, 0xB007]:
                    return True, "Warning: Coercion/Elements Discarded"
                else:
                    return False, f"Failed with status: 0x{code:04X}"
            else:
                return False, "Failed: No response from PACS"
        else:
            return False, "Failed: Association rejected or aborted"
            
    except Exception as e:
        logger.error(f"Error sending {filepath}: {e}")
        return False, str(e)

def verify_echo(pacs_ae, pacs_ip, pacs_port, local_ae="USB_UPLOADER"):
    """
    Sends a C-ECHO request to verify connectivity.
    Returns (success: bool, message: str)
    """
    try:
        ae = AE(ae_title=local_ae)
        ae.add_requested_context(Verification)
        assoc = ae.associate(pacs_ip, int(pacs_port), ae_title=pacs_ae)
        
        if assoc.is_established:
            status = assoc.send_c_echo()
            assoc.release()
            if status and status.Status == 0x0000:
                return True, "Connection Successful"
            else:
                return False, "Echo Failed"
        else:
            return False, "Connection Failed"
    except Exception as e:
        return False, str(e)

def get_dicom_file_info(filepath):
    """
    Returns (success, info_dict)
    info_dict contains 'sop_uid', 'patient_id', 'modality' or error msg in case of failure.
    """
    try:
        ds = dcmread(filepath, stop_before_pixels=True)
        return True, {
            'sop_uid': getattr(ds, 'SOPInstanceUID', None),
            'patient_id': getattr(ds, 'PatientID', 'Unknown'),
            'patient_name': str(getattr(ds, 'PatientName', 'Unknown')),
            'modality': getattr(ds, 'Modality', 'Unknown'),
            'study_date': getattr(ds, 'StudyDate', 'Unknown')
        }
    except InvalidDicomError:
        return False, "Not a valid DICOM file"
    except Exception as e:
        return False, str(e)
